"""Typed data models for the fault-localization subsystem (Assignment 2).

These dataclasses are the vocabulary shared between the localization backends
(the FauxPy adapter), the CLI, and the localization runner. Like the Assignment
1 models they are dependency-free and JSON-serialisable, so they drop straight
into the existing run-artifact infrastructure.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

from ..interfaces.fault_localization import FaultLocation
from ..models import ExecutionMode, Status


class LocalizationMode(str, Enum):
    """The family of fault-localization technique to run.

    Mirrors FauxPy's ``--family`` options plus a framework-level ``HYBRID`` mode
    that combines SBFL and MBFL (Assignment 2, Task 4). Subclassing :class:`str`
    keeps the value human-readable in JSON artifacts.
    """

    SBFL = "sbfl"
    MBFL = "mbfl"
    PS = "ps"        # predicate switching
    ST = "st"        # stack-trace
    HYBRID = "hybrid"
    LLM = "llm"


@dataclass
class LocalizationRequest:
    """Everything needed to run one localization, from CLI or config.

    Bundling the parameters keeps the backend's entry point stable as options
    accrete. Sensible defaults make the minimal command
    (``localize --project P --bug N``) a plain SBFL/Ochiai run.

    Attributes:
        project: BugsInPy project name.
        bug_id: Bug identifier within the project.
        backend: Localization backend name (currently only ``"fauxpy"``).
        mode: Which technique family to run (see :class:`LocalizationMode`).
        metric: SBFL suspiciousness metric name (used by SBFL and HYBRID).
        mbfl_technique: MBFL technique (``"metallaxis"`` or ``"muse"``).
        mutation_strategy: Mutant-selection strategy for MBFL (e.g. ``"random"``
            or ``"all"``).
        budget: Maximum number of mutants to evaluate (mutant-selection budget).
        alpha: Hybrid weight on the (normalised) SBFL score; MBFL gets
            ``1 - alpha``.
        seed: RNG seed for reproducible mutant selection / simulated spectra.
        top_n: Truncate the ranked result to at most this many locations
            (``None`` keeps all). Mirrors FauxPy's ``--top-n``.
        simulated: If ``True``, do not invoke real FauxPy/BugsInPy; derive a
            deterministic spectrum from the offline catalog instead. This is an
            *explicit, labelled* mode -- never a silent fallback.
        workdir: Directory bugs are checked out into (real mode).
    """

    project: str
    bug_id: int
    backend: str = "fauxpy"
    mode: LocalizationMode = LocalizationMode.SBFL
    metric: str = "ochiai"
    mbfl_technique: str = "metallaxis"
    mutation_strategy: str = "random"
    budget: int = 100
    alpha: float = 0.6
    seed: int = 42
    top_n: Optional[int] = None
    simulated: bool = False
    workdir: str = "workspace"
    bugsinpy_home: Optional[str] = None
    timeout_seconds: float = 600.0
    # Assignment 5 LLM-backend limits. FauxPy ignores these fields.
    model: str = ""
    temperature: float = 0.0
    llm_query_budget: int = 1
    llm_max_output_tokens: int = 1000
    llm_context_limit: int = 12000

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["mode"] = self.mode.value
        return data


@dataclass
class MutationStats:
    """Cost/observability metrics for an MBFL run (Assignment 2, Task 3).

    Populated whether or not a mutant-selection strategy trimmed the workload,
    so the effect of the budget is visible in the artifacts.
    """

    generated_mutants: int = 0
    selected_mutants: int = 0
    evaluated_mutants: int = 0
    generation_time_seconds: float = 0.0
    validation_time_seconds: float = 0.0
    total_time_seconds: float = 0.0
    strategy: str = ""
    budget: Optional[int] = None
    technique: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FaultLocalizationResult:
    """The full, serialisable outcome of one localization request.

    Attributes:
        project / bug_id: Which bug was localized.
        backend: Backend that produced the result (e.g. ``"fauxpy"``).
        mode: Technique family used (``sbfl``/``mbfl``/``ps``/``st``/``hybrid``).
        metric: SBFL metric used (empty for non-SBFL modes).
        execution_mode: ``real`` (FauxPy was invoked) or ``simulated``.
        status: Coarse success/failure/error status.
        ranked_locations: Suspicious locations, most-suspicious first.
        execution_time_seconds: Wall-clock time for the localization.
        mutation_stats: MBFL cost tracking, when applicable.
        metadata: Free-form extras (alpha, strategy, ground-truth rank, ...).
        message: Human-readable note (e.g. why a run degraded/failed).
    """

    project: str
    bug_id: int
    backend: str
    mode: LocalizationMode
    metric: str = ""
    execution_mode: ExecutionMode = ExecutionMode.SIMULATED
    status: Status = Status.SUCCESS
    ranked_locations: List[FaultLocation] = field(default_factory=list)
    execution_time_seconds: float = 0.0
    mutation_stats: Optional[MutationStats] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    message: str = ""

    def top(self, k: int) -> List[FaultLocation]:
        """Return the ``k`` most suspicious locations."""
        return self.ranked_locations[:k]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "project": self.project,
            "bug_id": self.bug_id,
            "backend": self.backend,
            "mode": self.mode.value,
            "metric": self.metric,
            "execution_mode": self.execution_mode.value,
            "status": self.status.value,
            "execution_time_seconds": round(self.execution_time_seconds, 6),
            "num_locations": len(self.ranked_locations),
            "ranked_locations": [
                loc.to_dict() for loc in self.ranked_locations
            ],
            "mutation_stats": (
                self.mutation_stats.to_dict() if self.mutation_stats else None
            ),
            "metadata": self.metadata,
            "message": self.message,
        }
