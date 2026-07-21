"""Thin wrapper around the raw BugsInPy shell commands.

This module is the *only* place in the framework that knows the concrete
``bugsinpy-*`` command names and their argument syntax. Every other component
(and the CLI) talks to BugsInPy exclusively through
:class:`~apr_framework.benchmarks.bugsinpy.adapter.BugsInPyBenchmark`, satisfying
the requirement that BugsInPy-specific commands stay hidden behind our own API.

Real-mode execution is only attempted when a BugsInPy checkout is discoverable
(via the ``BUGSINPY_HOME`` environment variable or an explicit path). When it is
not, the adapter falls back to the offline catalog instead of calling into this
module.
"""

from __future__ import annotations

import os
import re
import shlex
import site
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional


@dataclass
class ShellOutcome:
    """Captured result of a single subprocess invocation."""

    returncode: int
    stdout: str
    stderr: str
    command: List[str]
    duration_seconds: float = 0.0
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class BugsInPyShell:
    """Locates a BugsInPy install and runs its scripts via subprocess."""

    def __init__(self, home: Optional[Path] = None) -> None:
        """Args:
        home: Path to a BugsInPy clone. Defaults to ``$BUGSINPY_HOME``.
        """
        env_home = os.environ.get("BUGSINPY_HOME")
        self.home: Optional[Path] = Path(home) if home else (
            Path(env_home) if env_home else None
        )

    def is_available(self) -> bool:
        """Return ``True`` if a usable BugsInPy install can be found.

        We consider BugsInPy available when either its ``bin`` scripts are on
        ``$PATH`` or ``$BUGSINPY_HOME`` points at a checkout that contains the
        ``framework/bin`` directory.
        """
        if shutil.which("bugsinpy-checkout") is not None:
            return True
        if self.home is not None:
            return (self.home / "framework" / "bin" / "bugsinpy-checkout").exists()
        return False

    def _bin(self, script: str) -> str:
        """Resolve the absolute path (or bare name) of a bugsinpy-* script."""
        if self.home is not None:
            candidate = self.home / "framework" / "bin" / script
            if candidate.exists():
                return str(candidate)
        return script  # rely on $PATH

    def _run(
        self,
        args: List[str],
        cwd: Optional[Path] = None,
        timeout_seconds: Optional[float] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> ShellOutcome:
        """Run a command with captured output and an explicit timeout.

        Timeouts are represented as outcomes rather than allowed to escape as
        ``TimeoutExpired``.  This keeps the adapter's failure path structured
        and ensures stdout/stderr collected before the timeout are retained.
        """
        started = time.perf_counter()
        try:
            proc = subprocess.run(
                args,
                cwd=str(cwd.resolve()) if cwd else None,
                capture_output=True,
                text=True,
                check=False,
                timeout=timeout_seconds,
                env=env,
            )
            return ShellOutcome(
                proc.returncode,
                proc.stdout,
                proc.stderr,
                list(args),
                time.perf_counter() - started,
            )
        except subprocess.TimeoutExpired as exc:
            stdout = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            stderr = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            return ShellOutcome(
                -1,
                stdout,
                stderr,
                list(args),
                time.perf_counter() - started,
                timed_out=True,
            )
        except OSError as exc:
            return ShellOutcome(
                -1,
                "",
                str(exc),
                list(args),
                time.perf_counter() - started,
            )

    def _script_command(self, script: str, *args: str) -> List[str]:
        """Build a command that makes BugsInPy's shell failures observable."""
        resolved = self._bin(script)
        if self.home is not None and Path(resolved).is_file():
            # Upstream scripts often omit ``set -e`` and otherwise turn a
            # failed git/pip command into exit code zero.  Running them with
            # errexit preserves the first failing command's status.
            return ["bash", "-e", resolved, *args]
        return [resolved, *args]

    # -- Wrapped BugsInPy commands ------------------------------------------

    def checkout(
        self, project: str, bug_id: int, work_dir: Path, fixed: bool = False,
        timeout_seconds: Optional[float] = None,
    ) -> ShellOutcome:
        """Run ``bugsinpy-checkout`` for a bug into ``work_dir``.

        Mirrors ``bugsinpy-checkout -p <project> -v <0|1> -i <id> -w <dir>``.
        """
        return self._run(
            self._script_command(
                "bugsinpy-checkout",
                "-p", project,
                "-v", "1" if fixed else "0",
                "-i", str(bug_id),
                "-w", str(work_dir),
            ),
            timeout_seconds=timeout_seconds,
        )

    def compile(
        self, project_dir: Path, timeout_seconds: Optional[float] = None
    ) -> ShellOutcome:
        """Prepare the checkout in a controlled, failure-aware virtualenv.

        BugsInPy's upstream compile script writes its success flag even when a
        pip/setup command failed, and Python 3.12 venvs no longer contain
        setuptools by default.  This equivalent sequence checks every step and
        creates the marker only after successful dependency installation.
        """
        project_dir = project_dir.resolve()
        virtualenv = project_dir / "env"
        if virtualenv.exists():
            shutil.rmtree(virtualenv)

        commands: List[List[str]] = [
            [sys.executable, "-m", "venv", str(virtualenv)],
        ]
        python = virtualenv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        commands.append([
            str(python), "-m", "pip", "install", "--upgrade",
            "pip", "setuptools", "wheel",
        ])

        def sanitized_requirements(path: Path) -> Optional[Path]:
            if not path.is_file():
                return None
            lines = []
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                # ``pkg-resources==0.0.0`` is an Ubuntu pip-freeze artifact,
                # not a distributable dependency.
                if stripped.lower() == "pkg-resources==0.0.0":
                    continue
                # A pip freeze can contain an editable VCS install of the
                # project being checked out.  Installing it would clone the
                # same repository again and can replace the buggy worktree;
                # BugsInPy's setup script installs the local checkout below.
                egg = re.search(r"[#&]egg=([^&]+)", stripped, re.I)
                if stripped.startswith(("-e git+", "--editable git+")) and egg:
                    normalized_egg = re.sub(r"[-_.]+", "-", egg.group(1)).lower()
                    normalized_project = re.sub(
                        r"[-_.]+", "-", project_dir.name
                    ).lower()
                    if normalized_egg == normalized_project:
                        continue
                lines.append(line)
            if not lines:
                return None
            clean = project_dir / f".apr_{path.name}"
            clean.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return clean

        requirements = project_dir / "bugsinpy_requirements.txt"
        clean_requirements = sanitized_requirements(requirements)
        if clean_requirements:
            commands.append([
                str(python), "-m", "pip", "install", "-r",
                str(clean_requirements),
            ])

        project_requirements = project_dir / "requirements.txt"
        clean_project_requirements = sanitized_requirements(project_requirements)
        if clean_project_requirements:
            commands.append([
                str(python), "-m", "pip", "install", "-r",
                str(clean_project_requirements),
            ])

        # BugsInPy reproductions frequently keep test-only imports outside the
        # benchmark requirements file (for example PySnooper's
        # ``python_toolbox`` dependency).  Install a conventional project test
        # requirements file when present so collection uses the complete
        # bug-specific environment.
        for name in (
            "test_requirements.txt", "requirements-test.txt",
            "requirements_test.txt",
        ):
            candidate = project_dir / name
            clean_candidate = sanitized_requirements(candidate)
            if clean_candidate:
                commands.append([
                    str(python), "-m", "pip", "install", "-r",
                    str(clean_candidate),
                ])
                break

        # Frozen BugsInPy environments often pin pytest/py releases that fail
        # during import on Ubuntu 24.04's Python 3.12 (before any project test
        # is collected).  Keep the project dependencies but provide a current,
        # declared-compatible runner for the actual benchmark commands.
        commands.append([
            str(python), "-m", "pip", "install", "--upgrade",
            "pytest>=7", "py>=1.11", "six>=1.16",
            "urllib3>=1.26,<3", "requests>=2.31", "python-dateutil>=2.8.2",
            "setuptools<81",
        ])
        # cookiecutter's historical CLI assertions require Click 7.0's quoting
        # behavior; its setup.py permits Click >=5, while the later frozen
        # BugsInPy environment captured Click 7 and makes unrelated regression
        # tests fail.  Restore the version contemporary with this revision.
        if project_dir.name.lower() == "cookiecutter":
            commands.append([
                str(python), "-m", "pip", "install", "click==7.0",
            ])

        setup_file = project_dir / "bugsinpy_setup.sh"
        setup_commands: List[str] = []
        if setup_file.is_file():
            setup_commands = [
                line.strip()
                for line in setup_file.read_text(encoding="utf-8-sig").splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            ]

        stdout: List[str] = []
        stderr: List[str] = []
        rendered: List[str] = []
        duration = 0.0
        started = time.perf_counter()

        def remaining_timeout() -> Optional[float]:
            if timeout_seconds is None:
                return None
            return max(0.001, timeout_seconds - (time.perf_counter() - started))

        for command in commands:
            outcome = self._run(
                command, cwd=project_dir, timeout_seconds=remaining_timeout()
            )
            rendered.append(" ".join(command))
            stdout.append(outcome.stdout)
            stderr.append(outcome.stderr)
            duration += outcome.duration_seconds
            if not outcome.ok:
                return ShellOutcome(
                    outcome.returncode, "\n".join(stdout), "\n".join(stderr),
                    rendered, duration, outcome.timed_out,
                )

        env = self.project_environment(project_dir)
        for command in setup_commands:
            outcome = self._run(
                ["bash", "-o", "pipefail", "-c", command],
                cwd=project_dir,
                timeout_seconds=remaining_timeout(),
                env=env,
            )
            rendered.append(command)
            stdout.append(outcome.stdout)
            stderr.append(outcome.stderr)
            duration += outcome.duration_seconds
            if not outcome.ok:
                return ShellOutcome(
                    outcome.returncode, "\n".join(stdout), "\n".join(stderr),
                    rendered, duration, outcome.timed_out,
                )

        # Python 3.12 removed ``imp``.  A few historical BugsInPy revisions
        # use only ``imp.load_source``; provide that API from importlib in a
        # checkout-local compatibility directory without editing project code.
        if sys.version_info >= (3, 12):
            compatibility = project_dir / ".apr_compat"
            compatibility.mkdir(exist_ok=True)
            (compatibility / "imp.py").write_text(
                "from importlib.machinery import SourceFileLoader\n"
                "from importlib.util import module_from_spec, spec_from_loader\n\n"
                "def load_source(name, pathname, file=None):\n"
                "    loader = SourceFileLoader(name, pathname)\n"
                "    spec = spec_from_loader(name, loader)\n"
                "    module = module_from_spec(spec)\n"
                "    loader.exec_module(module)\n"
                "    return module\n",
                encoding="utf-8",
            )

        project_site_dirs = sorted(
            (virtualenv / "lib").glob("python*/site-packages")
        )
        if project_site_dirs:
            # A .pth file is processed after the standard library.  This makes
            # FauxPy/the framework importable to nested mutant subprocesses
            # without putting third-party backports (notably ``pathlib``) ahead
            # of Python 3.12's standard-library modules via PYTHONPATH.
            runtime_paths = list(site.getsitepackages())
            # Editable framework installs expose ``apr_framework`` from the
            # repository's src directory via a .pth file.  Adding only the
            # outer site-packages path does not recursively process that .pth,
            # so include the concrete source root as well.
            framework_source = Path(__file__).resolve().parents[3]
            if (framework_source / "apr_framework").is_dir():
                runtime_paths.insert(0, str(framework_source))
            (project_site_dirs[0] / "apr_framework_runtime.pth").write_text(
                "\n".join(runtime_paths) + "\n", encoding="utf-8"
            )
        (project_dir / "bugsinpy_compile_flag").write_text("1\n", encoding="utf-8")
        return ShellOutcome(
            0, "\n".join(stdout), "\n".join(stderr), rendered, duration
        )

    def test(
        self, project_dir: Path, timeout_seconds: Optional[float] = None,
        all_tests: bool = False,
    ) -> ShellOutcome:
        """Run each benchmark test command and preserve its real exit status.

        The upstream ``bugsinpy-test`` script captures command output in a Bash
        substitution and then exits zero even for tracebacks and collection
        failures.  Executing the copied ``bugsinpy_run_test.sh`` commands here
        is the only way to distinguish an expected red suite (pytest exit 1)
        from infrastructure failures (pytest exit 2--5).
        """
        project_dir = project_dir.resolve()
        run_file = project_dir / "bugsinpy_run_test.sh"
        if not run_file.is_file():
            return ShellOutcome(
                2, "", f"missing benchmark test command file: {run_file}",
                [str(run_file)],
            )

        commands = [
            line.strip()
            for line in run_file.read_text(encoding="utf-8-sig").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        if not commands:
            return ShellOutcome(
                5, "", f"benchmark test command file is empty: {run_file}",
                [str(run_file)],
            )

        if all_tests:
            commands = [
                "pytest -p apr_framework.testing.pytest_legacy_compat"
            ]

        env = self.project_environment(project_dir)
        project_python = project_dir / "env" / (
            "Scripts/python.exe" if os.name == "nt" else "bin/python"
        )
        stdout: List[str] = []
        stderr: List[str] = []
        rendered: List[str] = []
        total_duration = 0.0
        final_code = 0
        started = time.perf_counter()
        for raw in commands:
            # Some old BugsInPy entries invoke a pinned tox wrapper which is
            # incompatible with Python 3.12 before it even reaches pytest.
            # The benchmark's tox configuration delegates directly to pytest;
            # test dependencies were installed during preparation, so run the
            # same positional test selection in the prepared environment.
            tokens = shlex.split(raw)
            if tokens and Path(tokens[0]).name == "tox":
                if "--" in tokens:
                    positional = tokens[tokens.index("--") + 1:]
                else:
                    positional = [
                        token for token in tokens[1:]
                        if not token.startswith("-") and token not in {"py", "py3"}
                    ]
                raw = "pytest " + " ".join(shlex.quote(token) for token in positional)
            command = re.sub(
                r"^(?:py\.test|pytest)(?=\s|$)",
                f'"{project_python}" -m pytest',
                raw,
            )
            rendered.append(command)
            remaining = None
            if timeout_seconds is not None:
                remaining = max(0.001, timeout_seconds - (time.perf_counter() - started))
            outcome = self._run(
                ["bash", "-o", "pipefail", "-c", command],
                cwd=project_dir,
                timeout_seconds=remaining,
                env=env,
            )
            total_duration += outcome.duration_seconds
            stdout.append(outcome.stdout)
            stderr.append(outcome.stderr)
            if outcome.timed_out:
                final_code = -1
                return ShellOutcome(
                    final_code, "\n".join(stdout), "\n".join(stderr),
                    rendered, total_duration, timed_out=True,
                )
            # Exit 1 is pytest's documented "tests failed" result and remains
            # a valid red benchmark run.  Any other nonzero code is an
            # execution/collection/usage failure and stops the lifecycle.
            if outcome.returncode == 1:
                final_code = 1
            elif outcome.returncode != 0:
                final_code = outcome.returncode
                break

        return ShellOutcome(
            final_code, "\n".join(stdout), "\n".join(stderr), rendered,
            total_duration,
        )

    @staticmethod
    def project_environment(project_dir: Path) -> Dict[str, str]:
        """Environment exposing project dependencies to framework commands."""
        env = dict(os.environ)
        virtualenv = project_dir / "env"
        scripts = virtualenv / ("Scripts" if os.name == "nt" else "bin")
        env["VIRTUAL_ENV"] = str(virtualenv)
        env["PATH"] = str(scripts) + os.pathsep + env.get("PATH", "")

        python_paths = []
        compatibility = project_dir / ".apr_compat"
        if compatibility.is_dir():
            python_paths.append(str(compatibility))
        python_paths.append(str(project_dir))
        python_paths.extend(
            str(path)
            for path in sorted((virtualenv / "lib").glob("python*/site-packages"))
        )
        info = project_dir / "bugsinpy_bug.info"
        if info.is_file():
            match = re.search(
                r'^pythonpath="(?P<paths>.*)"$',
                info.read_text(encoding="utf-8-sig"),
                re.MULTILINE,
            )
            if match:
                python_paths.extend(
                    str((project_dir / part).resolve())
                    for part in match.group("paths").split(";") if part
                )
        existing = env.get("PYTHONPATH")
        if existing:
            python_paths.append(existing)
        env["PYTHONPATH"] = os.pathsep.join(python_paths)
        return env


# -- Output parsing ---------------------------------------------------------

_PYTEST_SUMMARY = re.compile(
    r"(?:(?P<failed>\d+) failed)?[,\s]*(?:(?P<passed>\d+) passed)?"
)
_FAIL_LINE = re.compile(r"^(FAILED|failed)\s+(?P<test>\S+)", re.MULTILINE)


def parse_test_output(output: str) -> "ParsedTests":
    """Best-effort parse of pytest/unittest output into counts.

    BugsInPy delegates to each project's own test runner, so output formats
    vary. This parser targets the common pytest summary line and ``FAILED``
    markers, falling back to zeros when nothing recognisable is found.
    """
    failed = passed = errors = 0
    failing: List[str] = []

    for match in re.finditer(r"(\d+)\s+(passed|failed|error|errors)\b", output, re.I):
        count = int(match.group(1))
        kind = match.group(2).lower()
        if kind == "passed":
            passed = count
        elif kind == "failed":
            failed = count
        else:
            errors = count

    # unittest commonly reports only ``Ran N tests`` plus OK/FAILED.  Preserve
    # that count when no pytest-style summary was available.
    if passed + failed + errors == 0:
        ran = re.search(r"Ran\s+(\d+)\s+tests?", output)
        if ran:
            total = int(ran.group(1))
            failures = re.search(r"failures=(\d+)", output)
            reported_errors = re.search(r"errors=(\d+)", output)
            failed = int(failures.group(1)) if failures else 0
            errors = int(reported_errors.group(1)) if reported_errors else 0
            passed = max(0, total - failed - errors)

    for match in _FAIL_LINE.finditer(output):
        failing.append(match.group("test"))

    return ParsedTests(
        passed=passed, failed=failed, errors=errors, failing_tests=failing
    )


@dataclass
class ParsedTests:
    """Parsed counts from a real test-run's textual output."""

    passed: int
    failed: int
    errors: int
    failing_tests: List[str]

    @property
    def total(self) -> int:
        return self.passed + self.failed + self.errors
