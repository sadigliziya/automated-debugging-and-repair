"""Abstract interface for evaluation runners.

An evaluation runner orchestrates the end-to-end repair pipeline for a set of
bugs (checkout -> test -> repair -> re-test) and is responsible for producing
persistent, structured artifacts for each run.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..config import EvaluationConfig
from ..models import EvaluationSummary


class EvaluationRunner(ABC):
    """Contract for components that execute evaluation runs."""

    name: str = "evaluation-runner"

    @abstractmethod
    def run(self, config: EvaluationConfig) -> EvaluationSummary:
        """Execute the pipeline for every bug in ``config`` and persist artifacts.

        Returns an :class:`~apr_framework.models.EvaluationSummary` describing
        the outcome. Implementations must write, at minimum, ``config.json``,
        ``results.json`` and ``execution.log`` into a per-run directory.
        """
