"""Shared, serialisable data models used across the framework.

These lightweight dataclasses form the *lingua franca* between components
(benchmarks, repair algorithms, evaluation runner, reporting). Keeping them in a
single dependency-free module avoids circular imports between the abstract
interfaces and the concrete implementations, and gives us stable, typed objects
to serialise into the JSON run artifacts.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class Status(str, Enum):
    """Coarse-grained outcome status shared by runs and pipeline steps.

    Subclassing :class:`str` makes the enum trivially JSON-serialisable and
    keeps the on-disk artifacts human-readable (``"success"`` instead of
    ``"Status.SUCCESS"``).
    """

    SUCCESS = "success"
    FAILURE = "failure"
    ERROR = "error"
    SKIPPED = "skipped"


class ExecutionMode(str, Enum):
    """Whether an operation talked to a real BugsInPy install or the catalog.

    ``REAL`` means the framework shelled out to a local BugsInPy checkout;
    ``SIMULATED`` means it answered from the bundled offline catalog. Every
    result records its mode so artifacts are never ambiguous about their origin.
    """

    REAL = "real"
    SIMULATED = "simulated"


def _to_serialisable(value: Any) -> Any:
    """Recursively convert dataclasses/enums into JSON-friendly primitives."""
    if isinstance(value, Enum):
        return value.value
    if hasattr(value, "to_dict") and callable(value.to_dict):
        return value.to_dict()
    if isinstance(value, dict):
        return {k: _to_serialisable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_serialisable(v) for v in value]
    return value


@dataclass(frozen=True)
class BugInfo:
    """Metadata describing a single benchmark bug.

    Attributes:
        project: Benchmark project name (e.g. ``"cookiecutter"``).
        bug_id: Numeric bug identifier within the project.
        python_version: Interpreter version the bug was recorded against.
        buggy_commit: VCS revision of the faulty program version.
        fixed_commit: VCS revision of the developer-fixed version.
        test_file: Path (relative to the project) of the relevant test file.
        description: Short human-readable description of the defect.
    """

    project: str
    bug_id: int
    python_version: Optional[str] = None
    buggy_commit: Optional[str] = None
    fixed_commit: Optional[str] = None
    test_file: Optional[str] = None
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return asdict(self)


@dataclass
class CheckoutResult:
    """Result of checking out a bug into a working directory."""

    project: str
    bug_id: int
    success: bool
    workdir: str
    mode: ExecutionMode = ExecutionMode.SIMULATED
    message: str = ""
    returncode: Optional[int] = None
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float = 0.0
    timed_out: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return _to_serialisable(asdict(self))


@dataclass
class TestResult:
    """Structured result of running a bug's test suite.

    ``success`` is ``True`` only when the suite is green (no failing tests),
    which for a *buggy* checkout is expected to be ``False``.
    """

    project: str
    bug_id: int
    total: int
    passed: int
    failed: int
    failing_tests: List[str] = field(default_factory=list)
    mode: ExecutionMode = ExecutionMode.SIMULATED
    raw_output: str = ""
    errors: int = 0
    returncode: Optional[int] = None
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float = 0.0
    timed_out: bool = False
    execution_error: Optional[str] = None
    command: List[str] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        """Whether a real test command executed and produced a test count."""
        return (
            not self.timed_out
            and not self.execution_error
            and self.total > 0
            and (
                self.returncode in (None, 0)
                or (self.returncode == 1 and self.failed > 0 and self.errors == 0)
            )
        )

    @property
    def success(self) -> bool:
        """True when the suite has at least one test and none are failing."""
        return self.valid and self.failed == 0 and self.errors == 0

    def summary(self) -> str:
        """One-line, log-friendly summary."""
        return (
            f"{self.total} run, {self.passed} passing, {self.failed} failing, "
            f"{self.errors} errors "
            f"({'green' if self.success else 'invalid' if not self.valid else 'red'})"
        )

    def to_dict(self) -> Dict[str, Any]:
        data = _to_serialisable(asdict(self))
        data["success"] = self.success
        data["valid"] = self.valid
        return data


@dataclass
class RepairResult:
    """Outcome of a repair attempt.

    Attributes:
        strategy: Name of the repair component that produced this result.
        applied: Whether the component actually proposed a change.
        is_correct_fix: Whether the proposed change is the known-correct
            (oracle) fix. Meaningful for the dummy repairer and for future
            oracle-based validation.
        patch: The proposed patch as a unified diff, or ``None`` for "no fix".
        summary: Human-readable summary of what happened.
        details: Optional free-form, JSON-serialisable extras. Added in
            Assignment 3 so a repairer that generates *many* candidate patches
            (the template repairer) can carry its full candidate report through
            the unchanged ``RepairAlgorithm.repair`` contract. Empty for the
            dummy repairer, so existing behaviour is unaffected.
    """

    strategy: str
    applied: bool
    is_correct_fix: bool
    patch: Optional[str] = None
    summary: str = ""
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BugEvaluation:
    """Full record of evaluating a single bug through the repair pipeline."""

    project: str
    bug_id: int
    status: Status
    checkout: CheckoutResult
    test_before: TestResult
    repair: RepairResult
    test_after: Optional[TestResult]
    fixed: bool
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return _to_serialisable(asdict(self)) | {
            "status": self.status.value,
            "checkout": self.checkout.to_dict(),
            "test_before": self.test_before.to_dict(),
            "repair": self.repair.to_dict(),
            "test_after": self.test_after.to_dict() if self.test_after else None,
        }


@dataclass
class EvaluationSummary:
    """Aggregate result of an evaluation run over several bugs."""

    run_id: str
    benchmark: str
    started_at: str
    finished_at: str
    status: Status
    evaluations: List[BugEvaluation] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.evaluations)

    @property
    def fixed(self) -> int:
        return sum(1 for e in self.evaluations if e.fixed)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "benchmark": self.benchmark,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "status": self.status.value,
            "totals": {
                "bugs": self.total,
                "fixed": self.fixed,
                "not_fixed": self.total - self.fixed,
            },
            "evaluations": [e.to_dict() for e in self.evaluations],
        }
