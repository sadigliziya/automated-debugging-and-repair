"""Genuine Assignment 5 LLM-FL -> retrieval repair -> assessment runner."""

from __future__ import annotations

import json
import os
import platform
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import __version__
from ..logging_utils import build_run_logger, close_logger
from ..repair.llm_assessor import AssessmentOptions
from ..repair.llm_repair import LLMRepairOptions
from ..repair.pipeline import RealRepairPipeline
from .runner import allocate_run_dir


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class FullLLMEvalConfig:
    """Configuration for at least two genuine full-pipeline bug runs."""

    bugs: List[Dict[str, Any]] = field(default_factory=list)
    model: str = ""
    temperature: float = 0.0
    context: List[str] = field(
        default_factory=lambda: ["failing-tests", "error-traceback"]
    )
    iterative: bool = True
    retrieval_budget: int = 3
    retrieval_max_results: int = 5
    retrieval_result_limit: int = 6000
    request_timeout_seconds: float = 90.0
    retries: int = 1
    query_budget: int = 6
    candidate_budget: int = 3
    max_iterations: int = 3
    max_output_tokens: int = 1200
    assessment_query_budget: int = 10
    assessment_timeout_seconds: float = 60.0
    assessment_max_output_tokens: int = 400
    metric: str = "ochiai"
    seed: int = 42
    output_dir: Path = Path("results/assignment05-real")
    workdir: Path = Path("/tmp/apr-assignment05-real")
    bugsinpy_home: Optional[Path] = None
    timeout_seconds: float = 600.0

    @classmethod
    def load(cls, path: Path) -> "FullLLMEvalConfig":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        cfg = cls(
            bugs=list(data.get("bugs", [])),
            model=str(data.get("model", "")),
            temperature=float(data.get("temperature", 0.0)),
            context=list(data.get("context", ["failing-tests", "error-traceback"])),
            iterative=bool(data.get("iterative", True)),
            retrieval_budget=int(data.get("retrieval_budget", 3)),
            retrieval_max_results=int(data.get("retrieval_max_results", 5)),
            retrieval_result_limit=int(data.get("retrieval_result_limit", 6000)),
            request_timeout_seconds=float(data.get("request_timeout_seconds", 90)),
            retries=int(data.get("retries", 1)),
            query_budget=int(data.get("query_budget", 6)),
            candidate_budget=int(data.get("candidate_budget", 3)),
            max_iterations=int(data.get("max_iterations", 3)),
            max_output_tokens=int(data.get("max_output_tokens", 1200)),
            assessment_query_budget=int(data.get("assessment_query_budget", 10)),
            assessment_timeout_seconds=float(data.get("assessment_timeout_seconds", 60)),
            assessment_max_output_tokens=int(data.get("assessment_max_output_tokens", 400)),
            metric=str(data.get("metric", "ochiai")),
            seed=int(data.get("seed", 42)),
            output_dir=Path(data.get("output_dir", "results/assignment05-real")),
            workdir=Path(data.get("workdir", "/tmp/apr-assignment05-real")),
            bugsinpy_home=Path(data["bugsinpy_home"]) if data.get("bugsinpy_home") else None,
            timeout_seconds=float(data.get("timeout_seconds", 600)),
        )
        unique = {(str(item.get("project")), int(item.get("bug_id", 0))) for item in cfg.bugs}
        if len(unique) < 2:
            raise ValueError("Assignment 5 evaluation requires at least two distinct bugs")
        if cfg.retrieval_budget < 1:
            raise ValueError("Assignment 5 full evaluation requires retrieval_budget >= 1")
        return cfg

    def to_dict(self) -> Dict[str, Any]:
        return {
            "bugs": self.bugs,
            "model": self.model or os.environ.get("GPT_RUB_MODEL", ""),
            "base_url": os.environ.get("GPT_RUB_BASE_URL", "").rstrip("/"),
            "temperature": self.temperature,
            "context": self.context,
            "iterative": self.iterative,
            "retrieval_budget": self.retrieval_budget,
            "retrieval_max_results": self.retrieval_max_results,
            "retrieval_result_limit": self.retrieval_result_limit,
            "request_timeout_seconds": self.request_timeout_seconds,
            "retries": self.retries,
            "query_budget": self.query_budget,
            "candidate_budget": self.candidate_budget,
            "max_iterations": self.max_iterations,
            "max_output_tokens": self.max_output_tokens,
            "assessment_query_budget": self.assessment_query_budget,
            "assessment_timeout_seconds": self.assessment_timeout_seconds,
            "assessment_max_output_tokens": self.assessment_max_output_tokens,
            "metric": self.metric,
            "seed": self.seed,
            "output_dir": str(self.output_dir),
            "workdir": str(self.workdir),
            "bugsinpy_home": str(self.bugsinpy_home) if self.bugsinpy_home else None,
            "timeout_seconds": self.timeout_seconds,
        }


class FullLLMEvaluationRunner:
    """Execute the real two-bug A5 pipeline without simulated fallbacks."""

    def run(self, config: FullLLMEvalConfig) -> Dict[str, Any]:
        run_dir = allocate_run_dir(config.output_dir)
        logger = build_run_logger(run_dir.name, run_dir / "execution.log")
        reports: List[Dict[str, Any]] = []
        payload = {
            "run_id": run_dir.name,
            "framework_version": __version__,
            "created_at": _now(),
            "execution_mode": "real",
            "environment": {
                "python": platform.python_version(),
                "platform": platform.platform(),
            },
            "config": config.to_dict(),
        }
        try:
            self._write(run_dir / "config.json", payload)
            for bug in config.bugs:
                project, bug_id = str(bug["project"]), int(bug["bug_id"])
                case_dir = run_dir / "cases" / f"{project}_{bug_id}"
                try:
                    result, artifact = RealRepairPipeline(
                        bugsinpy_home=config.bugsinpy_home,
                        workdir=config.workdir,
                        output_dir=case_dir,
                        timeout_seconds=config.timeout_seconds,
                    ).run(
                        project,
                        bug_id,
                        fl_mode="auto",
                        fl_backend="llm",
                        metric=config.metric,
                        seed=config.seed,
                        templates=None,
                        budget=config.candidate_budget,
                        max_lines=10,
                        ranker="generation",
                        technique="llm",
                        llm_options=self._repair_options(config),
                        assess=True,
                        assessment_options=self._assessment_options(config),
                    )
                    report = dict(result.details)
                    report["repair_time_seconds"] = report.get(
                        "total_time_seconds", 0.0
                    )
                    report["localization_time_seconds"] = report.get(
                        "localization_provenance", {}
                    ).get("execution_time_seconds", 0.0)
                    report["assessment_time_seconds"] = report.get(
                        "assessment", {}
                    ).get("total_time_seconds", 0.0)
                    report["pipeline_component_time_seconds"] = round(
                        report["localization_time_seconds"]
                        + report["repair_time_seconds"]
                        + report["assessment_time_seconds"], 6
                    )
                    report.update({"status": "success", "artifact_dir": str(artifact)})
                    logger.info(
                        "%s#%s locations=%s retrieval=%s candidates=%s plausible=%s correct=%s",
                        project,
                        bug_id,
                        len(report.get("suspicious_lines", [])),
                        report.get("llm", {}).get("retrieval_steps", 0),
                        report.get("candidates_total", 0),
                        report.get("plausible_count", 0),
                        report.get("correct_count", 0),
                    )
                except Exception as exc:
                    logger.exception("A5 full pipeline failed for %s#%s", project, bug_id)
                    report = {
                        "project": project,
                        "bug_id": bug_id,
                        "status": "error",
                        "execution_mode": "real",
                        "error": str(exc),
                        "artifact_dir": str(case_dir),
                        "fl_backend": "llm",
                        "retrieval_steps": 0,
                        "candidates_total": 0,
                        "plausible_count": 0,
                        "correct_count": 0,
                        "total_time_seconds": 0.0,
                    }
                reports.append(report)
            aggregate = self._aggregate(reports)
            self._write(run_dir / "results.json", {
                **payload,
                "reports": reports,
                "aggregate": aggregate,
            })
            (run_dir / "README.md").write_text(
                self._readme(run_dir.name, reports, aggregate), encoding="utf-8"
            )
            aggregate["run_dir"] = str(run_dir)
            return aggregate
        finally:
            close_logger(logger)

    @staticmethod
    def _repair_options(config: FullLLMEvalConfig) -> LLMRepairOptions:
        return LLMRepairOptions(
            model=config.model,
            temperature=config.temperature,
            request_timeout_seconds=config.request_timeout_seconds,
            retries=config.retries,
            query_budget=config.query_budget,
            candidate_budget=config.candidate_budget,
            max_patch_candidates=config.candidate_budget,
            max_iterations=config.max_iterations,
            max_output_tokens=config.max_output_tokens,
            context=config.context,
            iterative=config.iterative,
            retrieval_budget=config.retrieval_budget,
            retrieval_max_results=config.retrieval_max_results,
            retrieval_result_limit=config.retrieval_result_limit,
        )

    @staticmethod
    def _assessment_options(config: FullLLMEvalConfig) -> AssessmentOptions:
        return AssessmentOptions(
            model=config.model,
            temperature=config.temperature,
            request_timeout_seconds=config.assessment_timeout_seconds,
            max_output_tokens=config.assessment_max_output_tokens,
            query_budget=config.assessment_query_budget,
        )

    @staticmethod
    def _aggregate(reports: List[Dict[str, Any]]) -> Dict[str, Any]:
        return {
            "execution_mode": "real",
            "pipeline": "llm-fl -> llm-repair+retrieval -> llm-assessment",
            "bugs": [f"{item['project']}#{item['bug_id']}" for item in reports],
            "runs": len(reports),
            "successful_runs": sum(item.get("status") == "success" for item in reports),
            "llm_fl_locations": sum(len(item.get("suspicious_lines", [])) for item in reports),
            "actual_fault_ranks": {
                f"{item['project']}#{item['bug_id']}": item.get("actual_fault_rank")
                for item in reports
            },
            "retrieval_steps": sum(item.get("llm", {}).get("retrieval_steps", 0) for item in reports),
            "assessment_queries": sum(item.get("assessment", {}).get("query_count", 0) for item in reports),
            "candidates": sum(item.get("candidates_total", 0) for item in reports),
            "plausible": sum(item.get("plausible_count", 0) for item in reports),
            "correct": sum(item.get("correct_count", 0) for item in reports),
            "total_time_seconds": round(sum(item.get("total_time_seconds", 0) for item in reports), 6),
            "pipeline_component_time_seconds": round(sum(
                item.get("pipeline_component_time_seconds", 0) for item in reports
            ), 6),
        }

    @staticmethod
    def _readme(run_id: str, reports: List[Dict[str, Any]], aggregate: Dict[str, Any]) -> str:
        rows = []
        for item in reports:
            assessment = item.get("assessment", {})
            rows.append(
                f"| {item['project']}#{item['bug_id']} | {item.get('status')} | "
                f"{len(item.get('suspicious_lines', []))} | "
                f"{item.get('llm', {}).get('retrieval_steps', 0)} | "
                f"{item.get('candidates_total', 0)} | {item.get('plausible_count', 0)} | "
                f"{item.get('correct_count', 0)} | {assessment.get('query_count', 0)} | "
                f"{item.get('time_to_first_plausible')} | {item.get('total_time_seconds', 0)} |"
            )
        return "\n".join([
            f"# Assignment 5 real evaluation `{run_id}`",
            "",
            "Each successful row is a genuine BugsInPy checkout using LLM-FL, LLM repair with static retrieval, real test validation, and LLM assessment.",
            "",
            "| Bug | Status | LLM-FL locations | Retrieval steps | Candidates | Plausible | Correct | Assess queries | First plausible (s) | Total (s) |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            *rows,
            "",
            "## Aggregate",
            "",
            "```json",
            json.dumps(aggregate, indent=2),
            "```",
            "",
        ])

    @staticmethod
    def _write(path: Path, value: Dict[str, Any]) -> None:
        path.write_text(json.dumps(value, indent=2), encoding="utf-8")
