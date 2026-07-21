"""BugsInPy benchmark adapter.

:class:`BugsInPyBenchmark` implements the framework's :class:`Benchmark`
interface for the BugsInPy dataset. It operates in one of two modes,
transparently to the caller:

* **Real mode** -- when a BugsInPy checkout is discoverable (``$BUGSINPY_HOME``
  or ``bugsinpy-*`` on ``$PATH``), it shells out through
  :class:`~apr_framework.benchmarks.bugsinpy.shell.BugsInPyShell`.
* **Simulated mode** -- otherwise, it answers from the bundled offline catalog,
  so listing, checkout and testing still work end-to-end on any machine.

Either way, callers only ever see typed models; the raw ``bugsinpy-*`` commands
never leak past this class.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Union

from ...models import BugInfo, CheckoutResult, ExecutionMode, TestResult
from ...interfaces.benchmark import Benchmark
from . import catalog
from .shell import BugsInPyShell, ShellOutcome, parse_test_output


class BugsInPyExecutionError(RuntimeError):
    """Raised when a BugsInPy lifecycle command cannot be completed."""

    def __init__(self, stage: str, outcome: ShellOutcome) -> None:
        detail = outcome.stderr.strip() or outcome.stdout.strip() or "no output"
        suffix = " (timed out)" if outcome.timed_out else ""
        super().__init__(
            f"BugsInPy {stage} failed{suffix} with exit code "
            f"{outcome.returncode}: {detail}"
        )
        self.stage = stage
        self.outcome = outcome


class BugsInPyBenchmark(Benchmark):
    """Adapter exposing BugsInPy through the framework's benchmark API."""

    name = "bugsinpy"

    def __init__(
        self,
        home: Optional[Union[str, Path]] = None,
        force_simulated: bool = False,
        timeout_seconds: float = 600.0,
    ) -> None:
        """Args:
        home: Optional path to a BugsInPy clone (overrides ``$BUGSINPY_HOME``).
        force_simulated: If ``True``, never use real mode even when BugsInPy is
            installed. Useful for deterministic tests and demos.
        """
        self._shell = BugsInPyShell(Path(home) if home else None)
        self._force_simulated = force_simulated
        self.timeout_seconds = timeout_seconds

    # -- Mode handling ------------------------------------------------------

    @property
    def mode(self) -> ExecutionMode:
        """Return the mode this adapter will use for live operations."""
        if not self._force_simulated and self._shell.is_available():
            return ExecutionMode.REAL
        return ExecutionMode.SIMULATED

    def _use_real(self) -> bool:
        return self.mode is ExecutionMode.REAL

    # -- Discovery ----------------------------------------------------------

    def list_projects(self) -> List[str]:
        """Return all available BugsInPy project names."""
        return catalog.list_projects()

    def list_bugs(self, project: str) -> List[int]:
        """Return the available bug ids for ``project``."""
        if not catalog.project_exists(project):
            raise KeyError(f"Unknown BugsInPy project: {project!r}")
        return catalog.list_bugs(project)

    def get_bug(self, project: str, bug_id: int) -> BugInfo:
        """Return metadata for a single bug."""
        if not catalog.project_exists(project):
            raise KeyError(f"Unknown BugsInPy project: {project!r}")
        if bug_id not in catalog.list_bugs(project):
            raise KeyError(f"Unknown bug id {bug_id} for project {project!r}")
        details = catalog.bug_details(project, bug_id) or {}
        return BugInfo(
            project=project,
            bug_id=bug_id,
            python_version=details.get("python_version"),
            buggy_commit=details.get("buggy_commit"),
            fixed_commit=details.get("fixed_commit"),
            test_file=details.get("test_file"),
            description=details.get("description", ""),
        )

    def oracle_patch(self, project: str, bug_id: int) -> Optional[str]:
        """Return the illustrative correct patch for a bug, if catalogued."""
        return catalog.oracle_patch(project, bug_id)

    # -- Lifecycle ----------------------------------------------------------

    def checkout(
        self, project: str, bug_id: int, workdir: Union[str, Path]
    ) -> CheckoutResult:
        """Check out the buggy version of a bug into ``workdir``."""
        self.get_bug(project, bug_id)  # validates project/bug
        workdir = Path(workdir).expanduser().resolve()
        workdir.mkdir(parents=True, exist_ok=True)

        if self._use_real():
            outcome = self._shell.checkout(
                project, bug_id, workdir, fixed=False,
                timeout_seconds=self.timeout_seconds,
            )
            return CheckoutResult(
                project=project,
                bug_id=bug_id,
                success=outcome.ok,
                workdir=str(workdir / project),
                mode=ExecutionMode.REAL,
                message=(outcome.stderr.strip() or outcome.stdout.strip()
                         or "checked out via BugsInPy"),
                returncode=outcome.returncode,
                stdout=outcome.stdout,
                stderr=outcome.stderr,
                duration_seconds=outcome.duration_seconds,
                timed_out=outcome.timed_out,
            )

        # Simulated: create a placeholder project directory so downstream steps
        # (and the run artifacts) have a concrete, inspectable path.
        project_dir = workdir / project
        project_dir.mkdir(parents=True, exist_ok=True)
        return CheckoutResult(
            project=project,
            bug_id=bug_id,
            success=True,
            workdir=str(project_dir),
            mode=ExecutionMode.SIMULATED,
            message="checked out from offline catalog (BugsInPy not installed)",
        )

    def prepare(
        self, project: str, bug_id: int, workdir: Union[str, Path]
    ) -> bool:
        """Prepare/compile the environment (``bugsinpy-compile`` in real mode)."""
        if self._use_real():
            project_dir = Path(workdir).expanduser().resolve() / project
            outcome = self._shell.compile(
                project_dir, timeout_seconds=self.timeout_seconds
            )
            if not outcome.ok:
                raise BugsInPyExecutionError("preparation", outcome)
            return True
        return True  # nothing to compile in simulated mode

    def run_tests(
        self, project: str, bug_id: int, workdir: Union[str, Path]
    ) -> TestResult:
        """Run the bug's tests and return structured results."""
        if self._use_real():
            project_dir = Path(workdir).expanduser().resolve() / project
            outcome = self._shell.test(
                project_dir, timeout_seconds=self.timeout_seconds
            )
            return self._test_result(project, bug_id, outcome)
        return self._simulated_tests(project, bug_id)

    def run_tests_in_project(
        self, project: str, bug_id: int, project_dir: Union[str, Path],
        *, all_tests: bool = False,
    ) -> TestResult:
        """Run relevant or full tests in an already prepared isolated checkout."""
        if not self._use_real():
            return self._simulated_tests(project, bug_id)
        outcome = self._shell.test(
            Path(project_dir).expanduser().resolve(),
            timeout_seconds=self.timeout_seconds,
            all_tests=all_tests,
        )
        return self._test_result(project, bug_id, outcome)

    def _test_result(
        self, project: str, bug_id: int, outcome: ShellOutcome
    ) -> TestResult:
        parsed = parse_test_output(outcome.stdout + "\n" + outcome.stderr)
        error = None
        if outcome.timed_out:
            error = f"test command timed out after {self.timeout_seconds}s"
        elif outcome.returncode not in (0, 1):
            error = f"test command exited with code {outcome.returncode}"
        elif outcome.returncode == 1 and parsed.failed == 0:
            error = "test command exited with code 1 without reported test failures"
        elif parsed.total == 0:
            error = "test command executed zero tests"
        elif parsed.errors:
            error = f"test command reported {parsed.errors} collection/runtime errors"
        return TestResult(
            project=project, bug_id=bug_id, total=parsed.total,
            passed=parsed.passed, failed=parsed.failed, errors=parsed.errors,
            failing_tests=parsed.failing_tests, mode=ExecutionMode.REAL,
            raw_output=outcome.stdout + "\n" + outcome.stderr,
            returncode=outcome.returncode, stdout=outcome.stdout,
            stderr=outcome.stderr, duration_seconds=outcome.duration_seconds,
            timed_out=outcome.timed_out, execution_error=error,
            command=outcome.command,
        )

    def _simulated_tests(self, project: str, bug_id: int) -> TestResult:
        """Derive a deterministic test result from catalog metadata.

        A buggy checkout is expected to be red: one or more failing tests. When
        the bug carries full details we use its recorded counts; otherwise we
        assume a single failing test in a small suite.
        """
        details = catalog.bug_details(project, bug_id) or {}
        total = int(details.get("num_tests", 5))
        failing_names = list(details.get("failing_tests", []))
        failed = int(details.get("num_failing", max(1, len(failing_names) or 1)))
        if not failing_names:
            failing_names = [f"{project}::bug_{bug_id}_regression"]
        passed = max(total - failed, 0)
        return TestResult(
            project=project,
            bug_id=bug_id,
            total=total,
            passed=passed,
            failed=failed,
            failing_tests=failing_names,
            mode=ExecutionMode.SIMULATED,
            raw_output="simulated test run from offline catalog",
        )
