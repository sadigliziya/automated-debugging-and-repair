"""Abstract interface for fault localization components.

Fault localization is out of scope for this assignment but is a first-class
framework concern, so we fix its contract now. A localizer consumes a bug (and,
in richer settings, its test results/coverage) and returns a ranked list of
suspicious code locations that a downstream :class:`RepairAlgorithm` can target.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List, Optional

from ..models import BugInfo, TestResult


@dataclass(frozen=True)
class FaultLocation:
    """A single suspicious code location with a suspiciousness score.

    Attributes:
        file: Path to the source file, relative to the project root.
        line: 1-based line number.
        score: Suspiciousness in ``[0.0, 1.0]``; higher is more suspicious.
        function: Optional enclosing function/method name.
    """

    file: str
    line: int
    score: float
    function: Optional[str] = None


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
