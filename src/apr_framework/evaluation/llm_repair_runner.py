"""Real two-bug Assignment 4 LLM-repair evaluation matrix."""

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
from ..repair.llm_repair import LLMRepairOptions
from ..repair.pipeline import RealRepairPipeline
from .runner import allocate_run_dir


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class LLMRepairEvalConfig:
    """Configuration for the mandatory 2 bugs x 6 A4 cells."""

    bugs: List[Dict[str, Any]] = field(default_factory=list)
    fl_modes: List[str] = field(default_factory=lambda: ["auto", "perfect"])
    variants: List[Dict[str, Any]] = field(default_factory=lambda: [
        {"name": "single-shot", "context": [], "iterative": False},
        {"name": "context-enriched", "context": ["failing-tests", "error-traceback"], "iterative": False},
        {"name": "iterative", "context": ["failing-tests", "error-traceback"], "iterative": True},
    ])
    model: str = ""
    temperature: float = 0.0
    max_patch_candidates: int = 1
    request_timeout_seconds: float = 90.0
    retries: int = 1
    query_budget: int = 2
    candidate_budget: int = 2
    max_iterations: int = 2
    max_output_tokens: int = 1200
    feedback_limit: int = 3500
    code_context_limit: int = 7000
    test_context_limit: int = 4500
    error_context_limit: int = 4500
    metric: str = "ochiai"
    seed: int = 42
    output_dir: Path = Path("results/assignment04-real")
    workdir: Path = Path("/tmp/apr-assignment04-real")
    bugsinpy_home: Optional[Path] = None
    timeout_seconds: float = 600.0

    @classmethod
    def load(cls, path: Path) -> "LLMRepairEvalConfig":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        cfg = cls(
            bugs=list(data.get("bugs", [])),
            fl_modes=list(data.get("fl_modes", ["auto", "perfect"])),
            variants=list(data.get("variants", cls().variants)),
            model=str(data.get("model", "")),
            temperature=float(data.get("temperature", 0.0)),
            max_patch_candidates=int(data.get("max_patch_candidates", 1)),
            request_timeout_seconds=float(data.get("request_timeout_seconds", 90)),
            retries=int(data.get("retries", 1)),
            query_budget=int(data.get("query_budget", 2)),
            candidate_budget=int(data.get("candidate_budget", 2)),
            max_iterations=int(data.get("max_iterations", 2)),
            max_output_tokens=int(data.get("max_output_tokens", 1200)),
            feedback_limit=int(data.get("feedback_limit", 3500)),
            code_context_limit=int(data.get("code_context_limit", 7000)),
            test_context_limit=int(data.get("test_context_limit", 4500)),
            error_context_limit=int(data.get("error_context_limit", 4500)),
            metric=str(data.get("metric", "ochiai")),
            seed=int(data.get("seed", 42)),
            output_dir=Path(data.get("output_dir", "results/assignment04-real")),
            workdir=Path(data.get("workdir", "/tmp/apr-assignment04-real")),
            bugsinpy_home=Path(data["bugsinpy_home"]) if data.get("bugsinpy_home") else None,
            timeout_seconds=float(data.get("timeout_seconds", 600)),
        )
        if len(cfg.bugs) < 2:
            raise ValueError("Assignment 4 evaluation requires at least two bugs")
        if sorted(cfg.fl_modes) != ["auto", "perfect"]:
            raise ValueError("Assignment 4 evaluation requires auto and perfect FL")
        names = {item.get("name") for item in cfg.variants}
        if names != {"single-shot", "context-enriched", "iterative"}:
            raise ValueError("Assignment 4 requires all three LLM variants")
        return cfg

    def to_dict(self) -> Dict[str, Any]:
        return {
            "bugs": self.bugs, "fl_modes": self.fl_modes,
            "variants": self.variants,
            "model": self.model or os.environ.get("GPT_RUB_MODEL", ""),
            "base_url": os.environ.get("GPT_RUB_BASE_URL", "").rstrip("/"),
            "temperature": self.temperature,
            "max_patch_candidates": self.max_patch_candidates,
            "request_timeout_seconds": self.request_timeout_seconds,
            "retries": self.retries, "query_budget": self.query_budget,
            "candidate_budget": self.candidate_budget,
            "max_iterations": self.max_iterations,
            "max_output_tokens": self.max_output_tokens,
            "feedback_limit": self.feedback_limit,
            "code_context_limit": self.code_context_limit,
            "test_context_limit": self.test_context_limit,
            "error_context_limit": self.error_context_limit,
            "metric": self.metric, "seed": self.seed,
            "output_dir": str(self.output_dir), "workdir": str(self.workdir),
            "bugsinpy_home": str(self.bugsinpy_home) if self.bugsinpy_home else None,
            "timeout_seconds": self.timeout_seconds,
        }


class LLMRepairEvaluationRunner:
    """Execute and persist the required genuine 12-cell matrix."""

    def run(self, config: LLMRepairEvalConfig) -> Dict[str, Any]:
        run_dir = allocate_run_dir(config.output_dir)
        logger = build_run_logger(run_dir.name, run_dir / "execution.log")
        reports: List[Dict[str, Any]] = []
        try:
            payload = {
                "run_id": run_dir.name, "framework_version": __version__,
                "created_at": _now(),
                "environment": {"python": platform.python_version(), "platform": platform.platform()},
                "execution_mode": "real", "config": config.to_dict(),
            }
            self._write(run_dir / "config.json", payload)
            logger.info(
                "Assignment 4 real matrix: bugs=%d variants=%d FL=%s",
                len(config.bugs), len(config.variants), config.fl_modes,
            )
            for bug in config.bugs:
                for variant in config.variants:
                    for fl_mode in config.fl_modes:
                        reports.append(self._one(
                            config, run_dir, str(bug["project"]), int(bug["bug_id"]),
                            variant, fl_mode, logger,
                        ))
            aggregate = self._aggregate(reports)
            self._write(run_dir / "results.json", {
                **payload, "reports": reports, "aggregate": aggregate,
            })
            (run_dir / "README.md").write_text(
                self._readme(run_dir.name, reports, aggregate), encoding="utf-8"
            )
            aggregate["run_dir"] = str(run_dir)
            return aggregate
        finally:
            close_logger(logger)

    def _one(self, config, run_dir, project, bug_id, variant, fl_mode, logger):
        name = str(variant["name"])
        case = run_dir / "cases" / f"{project}_{bug_id}_{name}_{fl_mode}"
        opts = LLMRepairOptions(
            model=config.model, temperature=config.temperature,
            max_patch_candidates=config.max_patch_candidates,
            request_timeout_seconds=config.request_timeout_seconds,
            retries=config.retries, query_budget=config.query_budget,
            candidate_budget=config.candidate_budget,
            max_iterations=config.max_iterations,
            max_output_tokens=config.max_output_tokens,
            feedback_limit=config.feedback_limit,
            code_context_limit=config.code_context_limit,
            test_context_limit=config.test_context_limit,
            error_context_limit=config.error_context_limit,
            context=list(variant.get("context", [])),
            iterative=bool(variant.get("iterative", False)),
        )
        try:
            result, artifact = RealRepairPipeline(
                bugsinpy_home=config.bugsinpy_home, workdir=config.workdir,
                output_dir=case, timeout_seconds=config.timeout_seconds,
            ).run(
                project, bug_id, fl_mode=fl_mode, metric=config.metric,
                seed=config.seed, templates=None, budget=config.candidate_budget,
                max_lines=1, ranker="generation", technique="llm",
                llm_options=opts,
            )
            report = dict(result.details)
            report.update({"variant": name, "artifact_dir": str(artifact), "status": "success"})
            logger.info(
                "%s#%s %-16s %-7s q=%s cand=%s plausible=%s correct=%s stop=%s",
                project, bug_id, name, fl_mode, report["llm"]["query_count"],
                report["candidates_total"], report["plausible_count"],
                report["correct_count"], report["stop_reason"],
            )
            return report
        except Exception as exc:
            logger.exception("A4 cell failed: %s#%s %s %s", project, bug_id, name, fl_mode)
            return {
                "project": project, "bug_id": bug_id, "variant": name,
                "fl_mode": fl_mode, "execution_mode": "real", "status": "error",
                "error": str(exc), "artifact_dir": str(case),
                "candidates_total": 0, "plausible_count": 0, "correct_count": 0,
                "time_to_first_plausible": None, "total_time_seconds": 0.0,
                "iteration_count": 0, "stop_reason": "pipeline-error",
                "llm": {"query_count": 0},
            }

    @staticmethod
    def _aggregate(reports):
        by_variant = {}
        for name in ("single-shot", "context-enriched", "iterative"):
            rows = [item for item in reports if item["variant"] == name]
            by_variant[name] = {
                "cells": len(rows),
                "successful_cells": sum(item.get("status") == "success" for item in rows),
                "queries": sum(item.get("llm", {}).get("query_count", 0) for item in rows),
                "candidates": sum(item.get("candidates_total", 0) for item in rows),
                "plausible": sum(item.get("plausible_count", 0) for item in rows),
                "correct": sum(item.get("correct_count", 0) for item in rows),
                "total_time_seconds": round(sum(item.get("total_time_seconds", 0) for item in rows), 6),
            }
        return {
            "execution_mode": "real", "cells": len(reports),
            "bugs": sorted({f"{item['project']}#{item['bug_id']}" for item in reports}),
            "by_variant": by_variant,
        }

    @staticmethod
    def _readme(run_id, reports, aggregate):
        rows = []
        for item in reports:
            rows.append(
                f"| {item['project']}#{item['bug_id']} | {item['variant']} | {item['fl_mode']} | "
                f"{item.get('llm', {}).get('query_count', 0)} | {item.get('candidates_total', 0)} | "
                f"{item.get('plausible_count', 0)} | {item.get('correct_count', 0)} | "
                f"{item.get('time_to_first_plausible')} | {item.get('total_time_seconds')} | "
                f"{item.get('stop_reason')} |"
            )
        return "\n".join([
            f"# Assignment 4 real evaluation `{run_id}`", "",
            "Every row is a real BugsInPy checkout and real GPT@RUB request; simulations are not evidence.", "",
            "| Bug | Variant | FL | Queries | Candidates | Plausible | Correct | First plausible (s) | Total (s) | Stop |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
            *rows, "", "## Aggregate", "", "```json",
            json.dumps(aggregate, indent=2), "```", "",
            "Compare these rows with `results/assignment03-real/run_002/results.json`.",
        ]) + "\n"

    @staticmethod
    def _write(path: Path, value: Dict[str, Any]) -> None:
        path.write_text(json.dumps(value, indent=2), encoding="utf-8")
