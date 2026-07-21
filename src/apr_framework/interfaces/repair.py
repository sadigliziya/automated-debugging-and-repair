"""Abstract interface for repair algorithms.

The repair contract is deliberately broad enough to host both families of
techniques the framework must eventually support:

* Traditional APR (search-based, mutation-based, template-based, ...).
* LLM-based repair agents.

Both consume a :class:`RepairContext` (the bug plus whatever evidence has been
gathered about it) and return a :class:`~apr_framework.models.RepairResult`.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..interfaces.fault_localization import FaultLocation
from ..models import BugInfo, RepairResult, TestResult


@dataclass
class RepairContext:
    """Everything a repair algorithm may use to propose a patch.

    Bundling the inputs into one object keeps the :meth:`RepairAlgorithm.repair`
    signature stable as future assignments add evidence (fault locations,
    coverage, LLM prompts, ...).

    Attributes:
        bug: The bug under repair.
        workdir: Directory containing the checked-out (buggy) sources.
        test_result: Result of running the tests before repair, if available.
        fault_locations: Ranked suspicious locations, if fault localization ran.
        oracle_patch: The known-correct patch, when available (used by the
            dummy repairer and by oracle-based validation).
    """

    bug: BugInfo
    workdir: Path
    test_result: Optional[TestResult] = None
    fault_locations: List[FaultLocation] = field(default_factory=list)
    oracle_patch: Optional[str] = None
    benchmark: Optional[Any] = None
    artifact_dir: Optional[Path] = None
    localization_provenance: Dict[str, Any] = field(default_factory=dict)


class RepairAlgorithm(ABC):
    """Contract implemented by every repair component."""

    name: str = "repair-algorithm"

    @abstractmethod
    def repair(self, context: RepairContext) -> RepairResult:
        """Attempt to repair the bug described by ``context``.

        Implementations should be side-effect free with respect to the caller's
        state and return their outcome as a
        :class:`~apr_framework.models.RepairResult`.
        """
