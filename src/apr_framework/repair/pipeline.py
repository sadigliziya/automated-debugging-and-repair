"""End-to-end real BugsInPy -> localization -> template repair pipeline."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, List, Optional, Tuple

from ..benchmarks.bugsinpy.adapter import BugsInPyBenchmark
from ..evaluation.runner import allocate_run_dir
from ..interfaces.fault_localization import FaultLocation
from ..interfaces.repair import RepairContext
from ..localization import get_localizer
from ..localization.models import LocalizationMode, LocalizationRequest
from ..logging_utils import build_run_logger, close_logger
from ..models import RepairResult
from .template_repair import TemplateRepair
from .templates import TEMPLATES
from .validator import developer_patch, perfect_locations_from_diff


class RealRepairPipeline:
    """Coordinate a genuine single-bug Assignment 3 repair run."""

    def __init__(
        self,
        *,
        bugsinpy_home: Optional[Path],
        workdir: Path,
        output_dir: Path,
        timeout_seconds: float = 600.0,
    ) -> None:
        self.home = Path(bugsinpy_home).resolve() if bugsinpy_home else None
        self.workdir = Path(workdir).resolve()
        self.output_dir = Path(output_dir).resolve()
        self.timeout_seconds = timeout_seconds

    def run(
        self,
        project: str,
        bug_id: int,
        *,
        fl_mode: str,
        metric: str,
        seed: int,
        templates: Optional[List[str]],
        budget: int,
        max_lines: int,
        ranker: str,
        technique: str = "traditional",
        llm_options: Optional[Any] = None,
        llm_client: Optional[Any] = None,
        fl_backend: str = "fauxpy",
        assess: bool = False,
        assessment_options: Optional[Any] = None,
        assessment_client: Optional[Any] = None,
    ) -> Tuple[RepairResult, Path]:
        run_dir = allocate_run_dir(self.output_dir)
        logger = build_run_logger(run_dir.name, run_dir / "execution.log")
        benchmark = BugsInPyBenchmark(
            home=self.home, timeout_seconds=self.timeout_seconds
        )
        try:
            if benchmark.mode.value != "real":
                raise RuntimeError(
                    "real repair requires BugsInPy; pass --home or set BUGSINPY_HOME"
                )
            logger.info("Real repair run %s for %s#%s", run_dir.name, project, bug_id)
            logger.info(
                "FL mode=%s metric=%s technique=%s budget=%s",
                fl_mode, metric, technique, budget,
            )

            if fl_mode == "auto":
                request = LocalizationRequest(
                    project=project, bug_id=bug_id, mode=LocalizationMode.SBFL,
                    backend=fl_backend,
                    metric=metric, seed=seed, simulated=False,
                    workdir=str(self.workdir),
                    bugsinpy_home=str(self.home) if self.home else None,
                    timeout_seconds=self.timeout_seconds,
                    model=getattr(llm_options, "model", "") if llm_options else "",
                    temperature=getattr(llm_options, "temperature", 0.0) if llm_options else 0.0,
                    llm_query_budget=getattr(llm_options, "query_budget", 1) if llm_options else 1,
                    llm_max_output_tokens=getattr(llm_options, "max_output_tokens", 1000) if llm_options else 1000,
                    llm_context_limit=getattr(llm_options, "code_context_limit", 12000) if llm_options else 12000,
                )
                localizer_kwargs = {"logger": logger}
                if fl_backend == "llm" and llm_client is not None:
                    localizer_kwargs["client"] = llm_client
                localization = get_localizer(fl_backend, **localizer_kwargs).localize(request)
                if localization.execution_mode.value != "real":
                    raise RuntimeError("automated FL did not produce a real result")
                workspace = Path(localization.metadata["workspace"])
                project_dir = workspace / project
                fault_locations = localization.ranked_locations
                provenance = {
                    "execution_mode": "real",
                    "backend": localization.backend,
                    "mode": localization.mode.value,
                    "metric": localization.metric,
                    "report_dir": localization.metadata.get("report_dir"),
                    "execution_time_seconds": localization.execution_time_seconds,
                    "source": "live-localization-result",
                    "ranked_locations": [
                        {"rank": rank, **item.to_dict()}
                        for rank, item in enumerate(localization.ranked_locations, 1)
                    ],
                    "backend_metadata": localization.metadata,
                }
                (run_dir / "localization.json").write_text(
                    json.dumps(localization.to_dict(), indent=2), encoding="utf-8"
                )
            elif fl_mode == "perfect":
                workspace = self.workdir / (
                    f"{project}_{bug_id}_repair_{uuid.uuid4().hex[:12]}"
                )
                checkout = benchmark.checkout(project, bug_id, workspace)
                if not checkout.success:
                    raise RuntimeError(f"checkout failed: {checkout.message}")
                benchmark.prepare(project, bug_id, workspace)
                project_dir = Path(checkout.workdir)
                fault_locations = []
                provenance = {
                    "execution_mode": "real",
                    "source": "developer-patch",
                }
            else:
                raise ValueError(f"unknown FL mode: {fl_mode}")

            baseline = benchmark.run_tests_in_project(
                project, bug_id, project_dir, all_tests=False
            )
            if not baseline.valid or baseline.failed == 0:
                raise RuntimeError(
                    "buggy baseline must be a valid red test run: " + baseline.summary()
                )
            bug = benchmark.get_bug(project, bug_id)
            if not bug.fixed_commit:
                raise RuntimeError("BugsInPy metadata has no fixed commit")
            truth = developer_patch(
                project_dir, bug.fixed_commit, self.timeout_seconds
            )
            perfect = perfect_locations_from_diff(truth)
            if fl_mode == "perfect":
                fault_locations = [
                    FaultLocation(
                        file=item["file"], line=item["line"], score=1.0,
                        technique="perfect:developer-patch",
                        metadata=item,
                    )
                    for item in perfect
                ]
                provenance.update({
                    "fixed_commit": bug.fixed_commit,
                    "modified_locations": perfect,
                })

            enabled = templates or list(TEMPLATES)
            if technique == "traditional":
                repairer = TemplateRepair(
                    templates=enabled, budget=budget, max_lines=max_lines,
                    ranker=ranker,
                )
            elif technique == "llm":
                from .llm_repair import LLMRepair, LLMRepairOptions

                repairer = LLMRepair(
                    llm_options or LLMRepairOptions(), client=llm_client
                )
            else:
                raise ValueError(f"unknown repair technique: {technique}")
            context = RepairContext(
                bug=bug, workdir=project_dir, test_result=baseline,
                fault_locations=fault_locations, oracle_patch=truth,
                benchmark=benchmark, artifact_dir=run_dir,
                localization_provenance=provenance,
            )
            result = repairer.repair(context)
            ground_truth = result.details.get("ground_truth_location")
            actual_fault_rank = None
            if ground_truth:
                for index, item in enumerate(
                    result.details.get("suspicious_lines", []), 1
                ):
                    if (
                        item.get("file") == ground_truth.get("file")
                        and item.get("line") == ground_truth.get("line")
                    ):
                        actual_fault_rank = index
                        break
            result.details["actual_fault_rank"] = actual_fault_rank
            result.details.setdefault("localization_provenance", {})[
                "ground_truth_evaluation"
            ] = {
                "computed_after_localization": True,
                "actual_fault_rank": actual_fault_rank,
            }
            if assess:
                if technique != "llm":
                    raise ValueError("LLM assessment requires --technique llm")
                from .llm_assessor import AssessmentOptions, LLMPatchAssessor

                assessor = LLMPatchAssessor(
                    assessment_options or AssessmentOptions(
                        model=getattr(llm_options, "model", "")
                    ),
                    client=assessment_client or llm_client,
                )
                assessor.assess_report(context, result.details)
                ranked = sorted(
                    (item for item in result.details.get("patches", []) if item.get("plausible")),
                    key=lambda item: item.get("rank_after_assessment", 10**9),
                )
                if ranked:
                    result.patch = ranked[0]["candidate"]["diff"]
            result.details["workspace"] = str(workspace)
            result.details["project_dir"] = str(project_dir)
            result.details["baseline_test"] = baseline.to_dict()
            retrieval_trace = result.details.get("llm", {}).get("retrieval_trace")
            if retrieval_trace is not None:
                (run_dir / "retrieval_trace.json").write_text(
                    json.dumps({
                        "execution_mode": "real",
                        "project": project,
                        "bug_id": bug_id,
                        "steps": retrieval_trace,
                    }, indent=2),
                    encoding="utf-8",
                )
            conversation = result.details.get("llm", {}).get("conversation")
            if conversation is not None:
                (run_dir / "conversation_trace.json").write_text(
                    json.dumps({
                        "execution_mode": "real",
                        "project": project,
                        "bug_id": bug_id,
                        "safe_content_only": True,
                        "messages": conversation,
                    }, indent=2),
                    encoding="utf-8",
                )
            if "assessment" in result.details:
                (run_dir / "assessment.json").write_text(
                    json.dumps(result.details["assessment"], indent=2),
                    encoding="utf-8",
                )
            payload = {
                "status": "success", "execution_mode": "real",
                "project": project, "bug_id": bug_id,
                "result": result.to_dict(),
            }
            (run_dir / "results.json").write_text(
                json.dumps(payload, indent=2), encoding="utf-8"
            )
            (run_dir / "config.json").write_text(
                json.dumps({
                    "execution_mode": "real", "project": project,
                    "bug_id": bug_id, "fl_mode": fl_mode, "metric": metric,
                    "seed": seed, "technique": technique,
                    "fl_backend": fl_backend, "assess": assess,
                    "templates": enabled if technique == "traditional" else None,
                    "budget": budget,
                    "max_lines": max_lines, "ranker": ranker,
                    "llm": (
                        repairer.options.to_dict() if technique == "llm" else None
                    ),
                    "assessment": (
                        assessor.options.to_dict() if assess else None
                    ),
                    "timeout_seconds": self.timeout_seconds,
                    "workdir": str(self.workdir),
                    "bugsinpy_home": str(self.home) if self.home else None,
                }, indent=2), encoding="utf-8"
            )
            logger.info("Repair result: %s", result.summary)
            logger.info("Artifacts: %s", run_dir)
            return result, run_dir
        except Exception as exc:
            logger.exception("Real repair failed: %s", exc)
            (run_dir / "results.json").write_text(
                json.dumps({
                    "status": "error", "execution_mode": "real",
                    "project": project, "bug_id": bug_id, "error": str(exc),
                }, indent=2), encoding="utf-8"
            )
            raise
        finally:
            close_logger(logger)
