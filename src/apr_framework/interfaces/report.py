"""Abstract interface for report generators.

Report generators turn an :class:`~apr_framework.models.EvaluationSummary` into a
human-consumable artifact (Markdown, HTML, PDF, ...). A minimal Markdown
implementation ships in :mod:`apr_framework.reporting`; richer reporters can be
added later without touching the runner.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Union

from ..models import EvaluationSummary


class ReportGenerator(ABC):
    """Contract for rendering evaluation results into a report file."""

    name: str = "report-generator"

    @abstractmethod
    def generate(
        self, summary: EvaluationSummary, output_path: Union[str, Path]
    ) -> Path:
        """Render ``summary`` to ``output_path`` and return the written path."""
