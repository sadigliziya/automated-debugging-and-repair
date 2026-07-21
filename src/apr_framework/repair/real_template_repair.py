"""Real-source template generation and isolated validation pipeline."""

from __future__ import annotations

import re
import time
import math
from pathlib import Path
from typing import List, Optional, Tuple

from ..interfaces.repair import RepairContext
from ..models import RepairResult
from . import ranking, validator
from .models import CandidatePatch, PatchEvaluation, RepairReport
from .real_validator import RealPatchValidator
from .templates import TEMPLATES


def _params_at(lines: List[str], index: int) -> List[str]:
    """Return parameters visible from all lexically enclosing functions."""
    target_indent = len(lines[index]) - len(lines[index].lstrip())
    parameters: List[str] = []
    for position in range(index, -1, -1):
        match = re.match(r"^(\s*)(?:async\s+)?def\s+\w+\s*\(([^)]*)\)", lines[position])
        if match and len(match.group(1)) < target_indent:
            parameters.extend(
                item.strip().split("=")[0].split(":")[0].lstrip("*")
                for item in match.group(2).split(",") if item.strip()
            )
            target_indent = len(match.group(1))
    return list(dict.fromkeys(parameters))


class RealTemplateRepair:
    """Generate candidates from actual checked-out files and validate them."""

    def __init__(self, templates, budget, max_lines, ranker) -> None:
        self.templates = templates
        self.budget = budget
        self.max_lines = max_lines
        self.ranker = ranker

    def repair(self, context: RepairContext) -> RepairResult:
        if context.benchmark is None or not context.oracle_patch:
            raise ValueError("real repair requires benchmark and developer patch")
        project_dir = Path(context.workdir).resolve()
        artifact_dir = Path(context.artifact_dir or (project_dir.parent / "repair-artifacts"))
        patch_dir = artifact_dir / "candidate_diffs"
        patch_dir.mkdir(parents=True, exist_ok=True)
        (artifact_dir / "developer.patch").write_text(
            context.oracle_patch, encoding="utf-8"
        )
        isolation_root = project_dir.parent / f".apr_candidates_{time.time_ns()}"
        real_validator = RealPatchValidator(
            context.benchmark, context.bug.project, context.bug.bug_id,
            project_dir, isolation_root,
        )

        start = time.perf_counter()
        evaluations: List[PatchEvaluation] = []
        seen = set()
        time_to_first: Optional[float] = None
        targets = self._targets(context, project_dir)
        per_target_limit = max(1, math.ceil(self.budget / len(targets)))

        for file, line_no, fl_score in targets:
            if len(evaluations) >= self.budget:
                break
            target_start = len(evaluations)
            source_path = (project_dir / file).resolve()
            original_text = source_path.read_text(encoding="utf-8")
            trailing_newline = original_text.endswith("\n")
            original = original_text.splitlines()
            params = _params_at(original, line_no - 1)
            for template_name in self.templates:
                if len(evaluations) >= self.budget:
                    break
                for new_lines, _detail in TEMPLATES[template_name](
                    original, line_no - 1, params
                ):
                    if len(evaluations) - target_start >= per_target_limit:
                        break
                    patched_text = "\n".join(new_lines) + ("\n" if trailing_newline else "")
                    key = (file, patched_text)
                    if key in seen or patched_text == original_text:
                        continue
                    seen.add(key)
                    candidate_id = len(evaluations) + 1
                    diff = validator.make_diff(original, new_lines, file)
                    removed, added = validator.change_sets(diff)
                    candidate = CandidatePatch(
                        candidate_id=candidate_id, template=template_name,
                        file=file, line=line_no, diff=diff,
                        removed=removed, added=added,
                    )
                    diff_path = patch_dir / f"candidate_{candidate_id:04d}.patch"
                    diff_path.write_text(diff, encoding="utf-8")
                    plausible, correct, passed, total, error, validation = (
                        real_validator.validate(
                            candidate, patched_text, context.oracle_patch
                        )
                    )
                    validation["diff_artifact"] = str(diff_path)
                    evaluation = PatchEvaluation(
                        candidate=candidate, plausible=plausible, correct=correct,
                        tests_passed=passed, tests_total=total,
                        fl_score=fl_score, error=error,
                        generation_rank=candidate_id, validation=validation,
                    )
                    evaluations.append(evaluation)
                    if plausible and time_to_first is None:
                        time_to_first = time.perf_counter() - start
                    if len(evaluations) >= self.budget:
                        break

        total_time = time.perf_counter() - start
        report = self._report(
            context, targets, evaluations, time_to_first, total_time
        )
        ranked = ranking.rank_patches(evaluations, self.ranker)
        best = next((item for item in ranked if item.correct), ranked[0] if ranked else None)
        return RepairResult(
            strategy="template", applied=report.plausible_count > 0,
            is_correct_fix=report.correct_count > 0,
            patch=best.candidate.diff if best else None,
            summary=(
                f"{report.candidates_total} real candidates, "
                f"{report.plausible_count} plausible, {report.correct_count} correct"
            ),
            details=report.to_dict(),
        )

    def _targets(
        self, context: RepairContext, project_dir: Path
    ) -> List[Tuple[str, int, float]]:
        targets: List[Tuple[str, int, float]] = []
        seen = set()
        for location in context.fault_locations:
            file = Path(location.file).as_posix()
            source = (project_dir / file).resolve()
            if project_dir not in source.parents or not source.is_file():
                continue
            line_count = len(source.read_text(encoding="utf-8").splitlines())
            key = (file, location.line)
            if key in seen or not 1 <= location.line <= line_count:
                continue
            seen.add(key)
            targets.append((file, location.line, location.score))
        if not targets:
            raise RuntimeError("no suspicious location resolves to checked-out source")
        return targets[: self.max_lines]

    def _report(self, context, targets, evaluations, ttfp, total_time) -> RepairReport:
        ranked = ranking.rank_patches(evaluations, self.ranker)
        generated_plausible = sorted(
            (item for item in evaluations if item.plausible),
            key=lambda item: item.generation_rank,
        )
        generation_rank = ranking.first_correct_rank(generated_plausible)
        ranked_rank = ranking.first_correct_rank(ranked)
        perfect = validator.perfect_locations_from_diff(context.oracle_patch)
        modified_files = sorted({item[0] for item in validator.normalized_edits(
            context.oracle_patch
        )})
        technique = context.fault_locations[0].technique if context.fault_locations else ""
        return RepairReport(
            project=context.bug.project, bug_id=context.bug.bug_id,
            fl_mode="perfect" if technique.startswith("perfect") else "auto",
            fl_technique=technique, templates_enabled=list(self.templates),
            ranker=self.ranker, budget=self.budget,
            candidates_total=len(evaluations),
            plausible_count=sum(item.plausible for item in evaluations),
            correct_count=sum(item.correct for item in evaluations),
            time_to_first_plausible=ttfp, total_time_seconds=total_time,
            first_correct_rank_generation=generation_rank,
            first_correct_rank_ranked=ranked_rank,
            ground_truth_location=perfect[0] if perfect else None,
            suspicious_lines=[
                {"file": file, "line": line, "score": round(score, 6)}
                for file, line, score in targets
            ],
            patches=evaluations, execution_mode="real",
            localization_provenance=context.localization_provenance,
            developer_patch_source="git-diff:buggy-HEAD-to-fixed-commit",
            modified_files=modified_files,
            ranking_improved=(
                ranked_rank < generation_rank
                if ranked_rank is not None and generation_rank is not None else None
            ),
        )
