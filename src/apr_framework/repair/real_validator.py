"""Isolated real-checkout validation for Assignment 3 candidates."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, Tuple

from ..benchmarks.bugsinpy.adapter import BugsInPyBenchmark
from .models import CandidatePatch
from .validator import matches_ground_truth


class RealPatchValidator:
    """Validate each patch in a disposable Git worktree from buggy HEAD."""

    def __init__(
        self,
        benchmark: BugsInPyBenchmark,
        project: str,
        bug_id: int,
        project_dir: Path,
        isolation_root: Path,
    ) -> None:
        self.benchmark = benchmark
        self.project = project
        self.bug_id = bug_id
        self.project_dir = Path(project_dir).resolve()
        self.isolation_root = Path(isolation_root).resolve()
        self.isolation_root.mkdir(parents=True, exist_ok=True)

    def validate(
        self,
        candidate: CandidatePatch,
        patched_source: str,
        developer_diff: str,
    ) -> Tuple[bool, bool, int, int, str, Dict[str, Any]]:
        candidate_dir = (self.isolation_root / f"candidate_{candidate.candidate_id:04d}").resolve()
        if self.isolation_root not in candidate_dir.parents:
            raise RuntimeError("candidate isolation path escaped its configured root")

        validation: Dict[str, Any] = {
            "execution_mode": "real",
            "isolation": "git-worktree",
            "candidate_worktree": str(candidate_dir),
        }
        error = ""
        added = False
        try:
            checkout = self._run([
                "git", "-C", str(self.project_dir), "worktree", "add",
                "--detach", str(candidate_dir), "HEAD",
            ], cwd=self.project_dir)
            validation["isolation_setup"] = checkout
            if checkout["returncode"] != 0:
                return False, False, 0, 0, "worktree setup failed", validation
            added = True
            self._copy_benchmark_runtime(candidate_dir)
            validation["runtime_inputs"] = {
                "source_readmes": [
                    path.name for path in self.project_dir.glob("README*")
                    if path.is_file()
                ],
                "candidate_readme": (candidate_dir / "README.md").is_file(),
                "readme_backup": (
                    candidate_dir / "env" / ".apr_runtime_readme.md"
                ).is_file(),
            }

            target = (candidate_dir / candidate.file).resolve()
            if candidate_dir not in target.parents or not target.is_file():
                return False, False, 0, 0, "candidate target is missing or unsafe", validation
            target.write_text(patched_source, encoding="utf-8")

            env = self.benchmark._shell.project_environment(candidate_dir)
            python = candidate_dir / "env" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            compile_result = self._run(
                [str(python), "-m", "py_compile", str(target)],
                cwd=candidate_dir, env=env,
            )
            validation["compile"] = compile_result
            if compile_result["returncode"] != 0:
                return False, False, 0, 0, "candidate does not compile", validation

            relevant = self.benchmark.run_tests_in_project(
                self.project, self.bug_id, candidate_dir, all_tests=False
            )
            validation["failing_tests"] = relevant.to_dict()
            if not relevant.success:
                error = relevant.execution_error or "initially failing tests still fail"
                return False, False, relevant.passed, relevant.total, error, validation

            regression = self.benchmark.run_tests_in_project(
                self.project, self.bug_id, candidate_dir, all_tests=True
            )
            validation["regression_tests"] = regression.to_dict()
            plausible = regression.success
            correct = plausible and matches_ground_truth(candidate.diff, developer_diff)
            error = regression.execution_error or ("regression tests failed" if not plausible else "")
            return (
                plausible, correct,
                relevant.passed + regression.passed,
                relevant.total + regression.total,
                error, validation,
            )
        except Exception as exc:
            validation["exception"] = repr(exc)
            return False, False, 0, 0, str(exc), validation
        finally:
            if added:
                cleanup = self._run([
                    "git", "-C", str(self.project_dir), "worktree", "remove",
                    "--force", str(candidate_dir),
                ], cwd=self.project_dir)
                validation["isolation_cleanup"] = cleanup

    def _copy_benchmark_runtime(self, candidate_dir: Path) -> None:
        env_source = self.project_dir / "env"
        env_target = candidate_dir / "env"
        if not env_source.is_dir():
            raise RuntimeError(f"prepared environment is missing: {env_source}")
        os.symlink(env_source, env_target, target_is_directory=True)

        compatibility = self.project_dir / ".apr_compat"
        if compatibility.is_dir():
            os.symlink(
                compatibility, candidate_dir / ".apr_compat",
                target_is_directory=True,
            )

        for source in self.project_dir.glob("bugsinpy_*"):
            if source.is_file():
                shutil.copy2(source, candidate_dir / source.name)
        # Some BugsInPy checkout scripts leave project documentation outside
        # the buggy Git tree even though the historical full suite reads it.
        # Preserve those read-only runtime inputs in every isolated worktree.
        for source in self.project_dir.glob("README*"):
            if source.is_file():
                shutil.copy2(source, candidate_dir / source.name)
        readme = candidate_dir / "README.md"
        if not readme.is_file():
            # A regression test injected from the fixed revision can depend on
            # a README introduced after the buggy commit.  BugsInPy leaves that
            # file as checkout runtime data; recover it from the fixed commit
            # if Git worktree creation omitted the untracked copy.
            get_bug = getattr(self.benchmark, "get_bug", None)
            fixed_commit = (
                get_bug(self.project, self.bug_id).fixed_commit
                if callable(get_bug) else None
            )
            revisions = [
                revision for revision in (
                    fixed_commit, "origin/master", "origin/main"
                ) if revision
            ]
            for revision in revisions:
                recovered = self._run([
                    "git", "-C", str(self.project_dir), "show",
                    f"{revision}:README.md",
                ], cwd=self.project_dir)
                if recovered["returncode"] == 0:
                    readme.write_text(recovered["stdout"], encoding="utf-8")
                    break
        if readme.is_file():
            shutil.copy2(readme, candidate_dir / "env" / ".apr_runtime_readme.md")
        info = self.project_dir / "bugsinpy_bug.info"
        match = re.search(
            r'^test_file="(?P<paths>.*)"$',
            info.read_text(encoding="utf-8-sig"), re.MULTILINE,
        )
        if match:
            for relative in match.group("paths").split(";"):
                if not relative:
                    continue
                source = self.project_dir / relative
                target = candidate_dir / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)

    def _run(self, command, *, cwd: Path, env=None) -> Dict[str, Any]:
        started = time.perf_counter()
        try:
            completed = subprocess.run(
                command, cwd=str(cwd), capture_output=True, text=True,
                check=False, timeout=self.benchmark.timeout_seconds, env=env,
            )
            return {
                "command": list(command), "returncode": completed.returncode,
                "stdout": completed.stdout, "stderr": completed.stderr,
                "duration_seconds": time.perf_counter() - started,
                "timed_out": False,
            }
        except subprocess.TimeoutExpired as exc:
            return {
                "command": list(command), "returncode": -1,
                "stdout": exc.stdout or "", "stderr": exc.stderr or "",
                "duration_seconds": time.perf_counter() - started,
                "timed_out": True,
            }
