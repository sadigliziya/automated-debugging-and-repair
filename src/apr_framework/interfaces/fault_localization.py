"""Abstract interface for fault localization components.

The contract for fault localization was fixed as a skeleton in Assignment 1 and
is *implemented* in Assignment 2 (see :mod:`apr_framework.localization`). A
localizer consumes a bug (and, in richer settings, its test results/coverage)
and returns a ranked list of suspicious code locations that a downstream
:class:`RepairAlgorithm` can target.

:class:`FaultLocation` is the shared, serialisable unit of a localization
result. It grew two optional fields in Assignment 2 (``technique`` and
``metadata``); the additions are backward compatible with Assignment 1 callers.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from ..models import BugInfo, TestResult


@dataclass(frozen=True)
class FaultLocation:
    """A single suspicious code location with a suspiciousness score.

    Attributes:
        file: Path to the source file, relative to the project root.
        line: 1-based line number.
        score: Suspiciousness score; higher is more suspicious. Absolute scale
            depends on the metric/technique, so scores are only compared
            *relatively* (for ranking) unless explicitly normalised.
        function: Optional enclosing function/method name.
        technique: The technique/metric that produced this score, e.g.
            ``"sbfl:ochiai"``, ``"mbfl:metallaxis"`` or ``"hybrid"``.
        metadata: Free-form extra detail (raw counts, per-technique sub-scores,
            ...). Kept JSON-serialisable so it can be written into artifacts.
    """

    file: str
    line: int
    score: float
    function: Optional[str] = None
    technique: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serialisable representation."""
        return asdict(self)


class FaultLocalizer(ABC):
    """Contract for ranking suspicious locations for a bug.

    Future assignments will provide spectrum-based implementations (Tarantula,
    Ochiai, ...). The signature intentionally accepts the test results so
    coverage/spectrum data can be derived from them.
    """

    name: str = "fault-localizer"

    @abstractmethod
    def localize(
        self, bug: BugInfo, test_result: Optional[TestResult] = None
    ) -> List[FaultLocation]:
        """Return suspicious locations ranked most-suspicious first."""
