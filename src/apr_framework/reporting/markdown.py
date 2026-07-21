"""A minimal Markdown report generator.

This is a concrete, dependency-free implementation of the
:class:`ReportGenerator` interface. It is intentionally simple; richer reporters
(HTML, PDF) can be added later behind the same contract.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Union

from ..interfaces.report import ReportGenerator
from ..models import EvaluationSummary


class MarkdownReportGenerator(ReportGenerator):
    """Render an :class:`EvaluationSummary` as a Markdown file."""

    name = "markdown"

    def generate(
        self, summary: EvaluationSummary, output_path: Union[str, Path]
    ) -> Path:
        """Write a Markdown report for ``summary`` and return its path."""
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(self._render(summary), encoding="utf-8")
        return output_path

    def _render(self, summary: EvaluationSummary) -> str:
        lines: List[str] = [
            f"# Evaluation Report - {summary.run_id}",
            "",
            f"- **Benchmark:** {summary.benchmark}",
            f"- **Status:** {summary.status.value}",
            f"- **Started:** {summary.started_at}",
            f"- **Finished:** {summary.finished_at}",
            f"- **Bugs fixed:** {summary.fixed} / {summary.total}",
            "",
            "## Per-bug results",
            "",
            "| Project | Bug | Checkout | Tests before | Tests after | Repair | Fixed |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for e in summary.evaluations:
            after = e.test_after.summary() if e.test_after else "-"
            fix_kind = (
                "oracle patch" if e.repair.is_correct_fix else "no fix"
            )
            lines.append(
                f"| {e.project} | {e.bug_id} | "
                f"{'ok' if e.checkout.success else 'fail'} | "
                f"{e.test_before.summary()} | {after} | "
                f"{fix_kind} | {'yes' if e.fixed else 'no'} |"
            )
        lines.append("")
        return "\n".join(lines)
