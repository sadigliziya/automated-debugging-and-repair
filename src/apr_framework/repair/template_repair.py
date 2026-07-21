"""Template-based repair algorithm (Assignment 3, Task 1).

``TemplateRepair`` implements the framework's :class:`RepairAlgorithm` contract.
It walks the FL-suspected lines (supplied on the :class:`RepairContext`), applies
the enabled fix templates to generate candidate patches, validates each one, and
ranks the plausible ones. The full candidate report is returned inside
``RepairResult.details`` so the repair runner can persist it.

In real mode it delegates to :class:`RealTemplateRepair`, which reads the
checked-out source and validates isolated Git worktrees. Catalog
``repair_scenario`` snippets remain available only for explicit demonstrations.
"""

from __future__ import annotations

import time
from typing import List, Optional

from ..benchmarks.bugsinpy import catalog
from ..interfaces.repair import RepairAlgorithm, RepairContext
from ..models import RepairResult
from . import ranking, validator
from .models import CandidatePatch, PatchEvaluation, RepairReport
from .templates import TEMPLATES, params_of


class TemplateRepair(RepairAlgorithm):
    """Generate-and-validate repair using fix templates."""

    name = "template"

    def __init__(
        self,
        templates: Optional[List[str]] = None,
        budget: int = 50,
        max_lines: int = 10,
        ranker: str = "simplicity",
    ) -> None:
        """Args:
        templates: Enabled template names (default: all).
        budget: Max candidate patches to generate.
        max_lines: Max FL-suspected lines to target.
        ranker: Ranking strategy for plausible patches.
        """
        self.templates = templates or list(TEMPLATES.keys())
        self.budget = budget
        self.max_lines = max_lines
        self.ranker = ranker

    def repair(self, context: RepairContext) -> RepairResult:
        if context.benchmark is not None:
            from .real_template_repair import RealTemplateRepair

            return RealTemplateRepair(
                self.templates, self.budget, self.max_lines, self.ranker
            ).repair(context)
        bug = context.bug
        scenario = catalog.repair_scenario(bug.project, bug.bug_id)
        if not scenario:
            return RepairResult(
                strategy=self.name, applied=False, is_correct_fix=False,
                summary=f"no repair scenario catalogued for {bug.project}#{bug.bug_id}",
            )

        path = self._faulty_file(bug.project, bug.bug_id)
        buggy_lines = scenario["buggy_code"].splitlines()
        params = params_of(buggy_lines)
        truth = validator.ground_truth_diff(scenario, path)

        # FL mode chooses which lines to target; the runner puts them on the
        # context. Keep only lines inside the snippet, preserving FL rank order.
        targets = self._targets(context.fault_locations, len(buggy_lines))

        start = time.perf_counter()
        evaluations: List[PatchEvaluation] = []
        seen = set()
        time_to_first_plausible: Optional[float] = None

        for line_no, fl_score in targets:
            if len(evaluations) >= self.budget:
                break
            for template_name in self.templates:
                if len(evaluations) >= self.budget:
                    break
                template = TEMPLATES[template_name]
                for new_lines, _detail in template(buggy_lines, line_no - 1, params):
                    key = "\n".join(new_lines)
                    if key in seen:
                        continue
                    seen.add(key)
                    ev = self._evaluate(
                        new_lines, buggy_lines, path, scenario, truth,
                        template_name, line_no, fl_score, len(evaluations) + 1,
                    )
                    evaluations.append(ev)
                    if ev.plausible and time_to_first_plausible is None:
                        time_to_first_plausible = time.perf_counter() - start
                    if len(evaluations) >= self.budget:
                        break

        total_time = time.perf_counter() - start
        report = self._build_report(
            bug, context, scenario, path, targets, evaluations,
            time_to_first_plausible, total_time,
        )
        return self._to_result(report, evaluations)

    # -- Helpers ------------------------------------------------------------

    def _faulty_file(self, project: str, bug_id: int) -> str:
        locs = catalog.faulty_locations(project, bug_id) or []
        return locs[0]["file"] if locs else f"{project}.py"

    def _targets(self, fault_locations, num_lines):
        """(line, fl_score) pairs inside the snippet, in FL rank order, deduped."""
        targets = []
        seen = set()
        for loc in fault_locations:
            if 1 <= loc.line <= num_lines and loc.line not in seen:
                seen.add(loc.line)
                targets.append((loc.line, loc.score))
        return targets[: self.max_lines]

    def _evaluate(self, new_lines, buggy_lines, path, scenario, truth,
                  template_name, line_no, fl_score, candidate_id) -> PatchEvaluation:
        diff = validator.make_diff(buggy_lines, new_lines, path)
        removed, added = validator.change_sets(diff)
        candidate = CandidatePatch(
            candidate_id=candidate_id, template=template_name, file=path,
            line=line_no, diff=diff, removed=removed, added=added,
        )
        passed, total = validator.run_tests("\n".join(new_lines) + "\n", scenario)
        plausible = total > 0 and passed == total
        correct = plausible and validator.matches_ground_truth(diff, truth)
        return PatchEvaluation(
            candidate=candidate, plausible=plausible, correct=correct,
            tests_passed=passed, tests_total=total, fl_score=fl_score,
            generation_rank=candidate_id,
        )

    def _build_report(self, bug, context, scenario, path, targets, evaluations,
                      ttfp, total_time) -> RepairReport:
        ranked = ranking.rank_patches(evaluations, self.ranker)
        gen_order = sorted(
            (e for e in evaluations if e.plausible), key=lambda e: e.generation_rank
        )
        # Same comparison across every candidate, which is where the ranker's
        # effect is actually visible when only one patch is plausible.
        cand_gen_order = sorted(evaluations, key=lambda e: e.generation_rank)
        cand_ranked = ranking.rank_candidates(evaluations, self.ranker)
        plausible_count = sum(1 for e in evaluations if e.plausible)
        correct_count = sum(1 for e in evaluations if e.correct)
        fl_technique = (
            context.fault_locations[0].technique if context.fault_locations else ""
        )
        fl_mode = "perfect" if fl_technique.startswith("perfect") else "auto"
        gt_locs = catalog.faulty_locations(bug.project, bug.bug_id) or []
        return RepairReport(
            project=bug.project, bug_id=bug.bug_id, fl_mode=fl_mode,
            fl_technique=fl_technique, templates_enabled=list(self.templates),
            ranker=self.ranker, budget=self.budget,
            candidates_total=len(evaluations), plausible_count=plausible_count,
            correct_count=correct_count, time_to_first_plausible=ttfp,
            total_time_seconds=total_time,
            first_correct_rank_generation=ranking.first_correct_rank(gen_order),
            first_correct_rank_ranked=ranking.first_correct_rank(ranked),
            first_correct_candidate_rank_generation=ranking.first_correct_rank(
                cand_gen_order
            ),
            first_correct_candidate_rank_ranked=ranking.first_correct_rank(cand_ranked),
            ground_truth_location=gt_locs[0] if gt_locs else None,
            suspicious_lines=[{"line": l, "score": round(s, 6)} for l, s in targets],
            patches=evaluations,
        )

    def _to_result(self, report: RepairReport, evaluations) -> RepairResult:
        ranked = ranking.rank_patches(evaluations, self.ranker)
        best = next((e for e in ranked if e.correct), ranked[0] if ranked else None)
        summary = (
            f"{report.candidates_total} candidates, {report.plausible_count} plausible, "
            f"{report.correct_count} correct (fl={report.fl_mode}, ranker={report.ranker})"
        )
        return RepairResult(
            strategy=self.name,
            applied=report.plausible_count > 0,
            is_correct_fix=report.correct_count > 0,
            patch=best.candidate.diff if best else None,
            summary=summary,
            details=report.to_dict(),
        )
