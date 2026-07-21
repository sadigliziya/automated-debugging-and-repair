"""Evaluation runner for template-based repair (Assignment 3, Task 5).

Runs a matrix of bugs x FL modes (``auto`` / ``perfect``), applies the template
repairer with ranking, and writes structured artifacts reusing the Assignment
1/2 conventions (``run_XXX`` directory, teed logging, auto-increment):

* ``config.json``   -- exact configuration used;
* ``results.json``  -- per (bug, fl_mode) repair report + aggregate;
* ``README.md``     -- human-readable comparison table;
* ``execution.log`` -- timestamped log.

Per run it reports, for each bug and in aggregate: candidates generated, number
plausible, number correct, rank of the first correct patch (generation order vs
ranked order), time to first plausible patch, and total wall-clock time -- under
both FL modes, so ``auto`` vs ``perfect`` FL can be compared directly.
"""

from __future__ import annotations

import json
import platform
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import __version__
from ..benchmarks.bugsinpy import catalog
from ..interfaces.repair import RepairContext
from ..logging_utils import build_run_logger, close_logger
from ..models import BugInfo
from ..repair import fl, validator
from ..repair.template_repair import TemplateRepair
from ..repair.templates import TEMPLATES
from ..repair.pipeline import RealRepairPipeline
from .runner import allocate_run_dir


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _environment() -> Dict[str, str]:
    return {"python": platform.python_version(), "platform": platform.platform()}


@dataclass
class RepairEvalConfig:
    """Parsed configuration for a template-repair evaluation run."""

    simulated: bool = True
    seed: int = 42
    budget: int = 50
    max_lines: int = 10
    metric: str = "ochiai"
    ranker: str = "simplicity"
    templates: List[str] = field(default_factory=lambda: list(TEMPLATES.keys()))
    fl_modes: List[str] = field(default_factory=lambda: ["auto", "perfect"])
    output_dir: Path = Path("results/assignment03")
    workdir: Path = Path("workspace")
    bugsinpy_home: Optional[Path] = None
    timeout_seconds: float = 600.0
    bugs: List[Dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RepairEvalConfig":
        return cls(
            simulated=bool(data.get("simulated", True)),
            seed=int(data.get("seed", 42)),
            budget=int(data.get("budget", 50)),
            max_lines=int(data.get("max_lines", 10)),
            metric=str(data.get("metric", "ochiai")),
            ranker=str(data.get("ranker", "simplicity")),
            templates=list(data.get("templates", list(TEMPLATES.keys()))),
            fl_modes=list(data.get("fl_modes", ["auto", "perfect"])),
            output_dir=Path(data.get("output_dir", "results/assignment03")),
            workdir=Path(data.get("workdir", "workspace")),
            bugsinpy_home=(
                Path(data["bugsinpy_home"]) if data.get("bugsinpy_home") else None
            ),
            timeout_seconds=float(data.get("timeout_seconds", 600.0)),
            bugs=list(data.get("bugs", [])),
        )

    @classmethod
    def load(cls, path: Path) -> "RepairEvalConfig":
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"Repair eval config not found: {path}")
        config = cls.from_dict(json.loads(path.read_text(encoding="utf-8")))
        if not config.bugs:
            raise ValueError(f"Config {path} lists no bugs to evaluate.")
        return config

    def to_dict(self) -> Dict[str, Any]:
        return {
            "simulated": self.simulated, "seed": self.seed, "budget": self.budget,
            "max_lines": self.max_lines, "metric": self.metric,
            "ranker": self.ranker, "templates": self.templates,
            "fl_modes": self.fl_modes, "output_dir": str(self.output_dir),
            "workdir": str(self.workdir),
            "bugsinpy_home": (
                str(self.bugsinpy_home) if self.bugsinpy_home else None
            ),
            "timeout_seconds": self.timeout_seconds,
            "bugs": self.bugs,
        }


class RepairEvaluationRunner:
    """Runs the bugs x FL-modes repair matrix and writes Task 5 artifacts."""

    def run(self, config: RepairEvalConfig) -> Dict[str, Any]:
        run_dir = allocate_run_dir(Path(config.output_dir))
        logger = build_run_logger(run_dir.name, run_dir / "execution.log")
        try:
            logger.info("Template-repair evaluation %s", run_dir.name)
            logger.info("Framework version: %s", __version__)
            logger.info("Bugs=%d fl_modes=%s ranker=%s budget=%d",
                        len(config.bugs), config.fl_modes, config.ranker, config.budget)
            self._write_json(run_dir / "config.json", {
                "run_id": run_dir.name, "framework_version": __version__,
                "created_at": _utc_now_iso(), "environment": _environment(),
                "config": config.to_dict(),
            })

            reports: List[Dict[str, Any]] = []
            for bug in config.bugs:
                project, bug_id = str(bug["project"]), int(bug["bug_id"])
                for fl_mode in config.fl_modes:
                    report = self._repair_one(
                        config, project, bug_id, fl_mode, logger, run_dir
                    )
                    reports.append(report)

            aggregate = self._aggregate(config, reports)
            self._write_json(run_dir / "results.json", {
                "run_id": run_dir.name, "created_at": _utc_now_iso(),
                "config": config.to_dict(), "reports": reports,
                "aggregate": aggregate,
            })
            (run_dir / "README.md").write_text(
                self._render_readme(config, reports, aggregate, run_dir.name),
                encoding="utf-8",
            )
            logger.info("Artifacts written to %s", run_dir)
            aggregate["run_dir"] = str(run_dir)
            return aggregate
        finally:
            close_logger(logger)

    # -- Per (bug, fl_mode) -------------------------------------------------

    def _repair_one(
        self, config, project, bug_id, fl_mode, logger, run_dir
    ) -> Dict[str, Any]:
        if not config.simulated:
            case_root = (
                run_dir / "cases" / f"{project}_{bug_id}_{fl_mode}"
            )
            pipeline = RealRepairPipeline(
                bugsinpy_home=config.bugsinpy_home,
                workdir=config.workdir,
                output_dir=case_root,
                timeout_seconds=config.timeout_seconds,
            )
            try:
                result, artifact_dir = pipeline.run(
                    project, bug_id, fl_mode=fl_mode, metric=config.metric,
                    seed=config.seed, templates=config.templates,
                    budget=config.budget, max_lines=config.max_lines,
                    ranker=config.ranker,
                )
                report = result.details
                report["artifact_dir"] = str(artifact_dir)
                logger.info(
                    "  %-14s %-7s cand=%d plausible=%d correct=%d",
                    f"{project}#{bug_id}", fl_mode,
                    report["candidates_total"], report["plausible_count"],
                    report["correct_count"],
                )
                return report
            except Exception as exc:
                logger.exception(
                    "Real repair failed for %s#%s (%s): %s",
                    project, bug_id, fl_mode, exc,
                )
                return {
                    "project": project, "bug_id": bug_id,
                    "fl_mode": fl_mode, "execution_mode": "real",
                    "status": "error", "error": str(exc),
                    "artifact_dir": str(case_root),
                    "candidates_total": 0, "plausible_count": 0,
                    "correct_count": 0,
                }

        scenario = catalog.repair_scenario(project, bug_id)
        if not scenario:
            logger.warning("No repair scenario for %s#%s; skipping.", project, bug_id)
            return {"project": project, "bug_id": bug_id, "fl_mode": fl_mode,
                    "error": "no repair scenario", "candidates_total": 0,
                    "plausible_count": 0, "correct_count": 0}

        locs = (catalog.faulty_locations(project, bug_id) or [{"file": f"{project}.py"}])
        path = locs[0]["file"]
        # Confirm the bug reproduces (previously failing tests) and size the suite.
        passed, total = validator.run_tests(scenario["buggy_code"] + "\n", scenario)
        total_failing = max(1, total - passed)

        if fl_mode == "perfect":
            fault_locations = fl.perfect_locations(scenario, path)
        else:
            fault_locations = fl.auto_locations(
                scenario, path, total_failing=total_failing,
                total_passing=passed, seed=config.seed, metric=config.metric)

        repairer = TemplateRepair(
            templates=config.templates, budget=config.budget,
            max_lines=config.max_lines, ranker=config.ranker)
        context = RepairContext(
            bug=BugInfo(project=project, bug_id=bug_id),
            workdir=Path(config.output_dir), fault_locations=fault_locations)
        result = repairer.repair(context)
        report = result.details
        logger.info(
            "  %-14s %-7s cand=%d plausible=%d correct=%d ttfp=%s "
            "first_correct gen=%s ranked=%s",
            f"{project}#{bug_id}", fl_mode, report["candidates_total"],
            report["plausible_count"], report["correct_count"],
            report["time_to_first_plausible"],
            report["first_correct_rank_generation"],
            report["first_correct_rank_ranked"])
        return report

    # -- Aggregate + README -------------------------------------------------

    def _aggregate(self, config, reports) -> Dict[str, Any]:
        by_mode: Dict[str, Any] = {}
        for mode in config.fl_modes:
            rows = [r for r in reports if r.get("fl_mode") == mode]
            ttfps = [r["time_to_first_plausible"] for r in rows
                     if r.get("time_to_first_plausible") is not None]
            by_mode[mode] = {
                "bugs": len(rows),
                "candidates_total": sum(r.get("candidates_total", 0) for r in rows),
                "plausible_total": sum(r.get("plausible_count", 0) for r in rows),
                "correct_total": sum(r.get("correct_count", 0) for r in rows),
                "bugs_with_plausible": sum(1 for r in rows if r.get("plausible_count", 0) > 0),
                "bugs_with_correct": sum(1 for r in rows if r.get("correct_count", 0) > 0),
                "mean_time_to_first_plausible": (
                    round(sum(ttfps) / len(ttfps), 6) if ttfps else None),
            }
        return {
            "seed": config.seed, "ranker": config.ranker,
            "templates": config.templates, "fl_modes": config.fl_modes,
            "bugs": [f"{b['project']}#{b['bug_id']}" for b in config.bugs],
            "by_fl_mode": by_mode,
        }

    def _render_readme(self, config, reports, aggregate, run_id) -> str:
        header = ("| Bug | FL mode | Candidates | Plausible | Correct | "
                  "First correct (gen) | First correct (ranked) | "
                  "Time to 1st plausible (s) | Total time (s) |")
        sep = "| " + " | ".join(["---"] * 9) + " |"
        rows = []
        for r in reports:
            rows.append(
                f"| {r['project']}#{r['bug_id']} | {r.get('fl_mode','?')} | "
                f"{r.get('candidates_total',0)} | {r.get('plausible_count',0)} | "
                f"{r.get('correct_count',0)} | {r.get('first_correct_rank_generation')} | "
                f"{r.get('first_correct_rank_ranked')} | "
                f"{r.get('time_to_first_plausible')} | {r.get('total_time_seconds')} |")
        mode_lines = []
        for mode, m in aggregate["by_fl_mode"].items():
            mode_lines.append(
                f"- **{mode}**: {m['bugs_with_correct']}/{m['bugs']} bugs repaired "
                f"(correct), {m['bugs_with_plausible']}/{m['bugs']} with a plausible "
                f"patch; {m['candidates_total']} candidates, {m['plausible_total']} "
                f"plausible, {m['correct_total']} correct; mean time to first "
                f"plausible {m['mean_time_to_first_plausible']}s.")
        return _README_TEMPLATE.format(
            run_id=run_id, ranker=config.ranker, seed=config.seed,
            mode="simulated" if config.simulated else "real",
            templates=", ".join(config.templates),
            bug_list="\n".join(f"- `{b}`" for b in aggregate["bugs"]),
            table="\n".join([header, sep] + rows),
            mode_summary="\n".join(mode_lines))

    @staticmethod
    def _write_json(path: Path, payload: Dict[str, Any]) -> None:
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


_README_TEMPLATE = """# Assignment 3 - Template-Based Repair Evaluation ({run_id})

Auto-generated by `apr_framework evaluate-repair`.

- **Technique:** template-based APR (generate-and-validate with fix patterns).
- **Execution mode:** **{mode}**.
- **Ranker:** {ranker} (seed {seed}).
- **Templates enabled:** {templates}.
- **Classification:** *plausible* = targeted failing tests and the required
  regression/full suite pass; *correct* = plausible AND the normalized source
  edits match the real BugsInPy developer diff (catalog diff in simulation).

## Bugs evaluated

{bug_list}

## Per (bug, FL mode) results

{table}

## Auto vs perfect FL

{mode_summary}

## How to read this

`First correct (gen)` is the rank of the first correct patch in generation
order; `First correct (ranked)` is its rank after the ranker reorders the
plausible patches. A lower rank is better. Under **perfect** FL the repairer
only targets the ground-truth line, so it generates fewer candidates and cannot
produce a spurious plausible-but-incorrect patch on a neighbouring line -- which
is why the plausible/correct counts can differ from **auto** FL.
"""
