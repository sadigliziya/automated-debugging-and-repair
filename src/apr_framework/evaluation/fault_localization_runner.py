"""Runners and artifacts for fault localization (Assignment 2).

Two runners, both reusing the Assignment 1 run-artifact conventions
(``run_XXX`` directories, ``build_run_logger`` teed logging, ``allocate_run_dir``
auto-increment):

* :class:`LocalizationRunner` -- runs *one* :class:`LocalizationRequest` and
  writes ``config.json`` / ``results.json`` / ``execution.log`` (used by the
  ``localize`` CLI command).
* :class:`LocalizationEvaluationRunner` -- runs a *matrix* of bugs x techniques,
  computes the ground-truth rank and Top-k accuracy for each, and additionally
  writes ``comparison_summary.json`` and a human-readable ``README.md`` (used by
  the ``evaluate-localization`` CLI command and by Assignment 2, Task 5).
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
from ..benchmarks.bugsinpy.adapter import BugsInPyBenchmark
from ..localization import get_localizer
from ..localization.base import LocalizationError
from ..localization.models import (
    FaultLocalizationResult,
    LocalizationMode,
    LocalizationRequest,
)
from ..localization.ranking import accuracy_at_k, rank_of_faulty_line
from ..logging_utils import build_run_logger, close_logger
from ..models import Status
from ..repair.validator import developer_patch, perfect_locations_from_diff
from .runner import allocate_run_dir

#: How many ranked locations to persist per result (keeps artifacts readable).
_MAX_STORED_LOCATIONS = 15
#: Top-k cut-offs reported by the evaluation.
_TOPK = (1, 5, 10)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ground_truth(project: str, bug_id: int) -> Optional[List[Dict[str, Any]]]:
    """Return catalogued faulty locations for a bug, or ``None`` if unknown."""
    details = catalog.bug_details(project, bug_id) or {}
    return details.get("faulty_locations")


def _developer_ground_truth(
    result: FaultLocalizationResult,
    project: str,
    bug_id: int,
    bugsinpy_home: Optional[str],
    timeout_seconds: float,
) -> tuple[Optional[List[Dict[str, Any]]], Dict[str, Any]]:
    """Derive evaluation-only ground truth from the real developer commit."""
    workspace = result.metadata.get("workspace")
    if result.execution_mode.value != "real" or not workspace:
        return None, {}
    benchmark = BugsInPyBenchmark(
        home=bugsinpy_home, timeout_seconds=timeout_seconds
    )
    bug = benchmark.get_bug(project, bug_id)
    if not bug.fixed_commit:
        return None, {}
    project_dir = Path(workspace) / project
    patch = developer_patch(project_dir, bug.fixed_commit, timeout_seconds)
    locations = perfect_locations_from_diff(patch)
    return locations or None, {
        "source": "git-diff:buggy-HEAD-to-fixed-commit",
        "fixed_commit": bug.fixed_commit,
        "modified_locations": locations,
        "used_for_localization": False,
    }


def _environment() -> Dict[str, str]:
    return {"python": platform.python_version(), "platform": platform.platform()}


def _result_record(
    result: FaultLocalizationResult, rank: Optional[int]
) -> Dict[str, Any]:
    """Serialise a result for an artifact, trimming the location list."""
    data = result.to_dict()
    data["ranked_locations"] = data["ranked_locations"][:_MAX_STORED_LOCATIONS]
    data["faulty_line_rank"] = rank
    data["top_k"] = {f"top_{k}": (rank is not None and rank <= k) for k in _TOPK}
    return data


# ===========================================================================
# Single-request runner (the `localize` command)
# ===========================================================================

class LocalizationRunner:
    """Runs one localization request and writes a structured run directory."""

    def __init__(self, output_dir: Path = Path("runs/localization")) -> None:
        self._output_dir = Path(output_dir)

    def run(self, request: LocalizationRequest) -> FaultLocalizationResult:
        """Execute ``request``, persist artifacts, and return the result."""
        run_dir = allocate_run_dir(self._output_dir)
        logger = build_run_logger(run_dir.name, run_dir / "execution.log")
        try:
            logger.info("Fault-localization run %s", run_dir.name)
            logger.info("Framework version: %s", __version__)
            logger.info("Backend: %s", request.backend)
            logger.info("Request: %s", json.dumps(request.to_dict()))

            self._write_json(run_dir / "config.json", {
                "run_id": run_dir.name,
                "framework_version": __version__,
                "created_at": _utc_now_iso(),
                "environment": _environment(),
                "request": request.to_dict(),
            })

            localizer = get_localizer(request.backend, logger=logger)
            result = localizer.localize(request)

            if result.execution_mode.value == "real":
                gt, provenance = _developer_ground_truth(
                    result, request.project, request.bug_id,
                    request.bugsinpy_home, request.timeout_seconds,
                )
                result.metadata["ground_truth_provenance"] = provenance
            else:
                gt = _ground_truth(request.project, request.bug_id)
            rank = rank_of_faulty_line(result.ranked_locations, gt) if gt else None
            if gt:
                result.metadata["faulty_line_rank"] = rank
                logger.info("Ground-truth faulty-line rank: %s", rank)
            else:
                logger.info("No ground-truth faulty location catalogued for this bug.")

            logger.info(
                "Result: status=%s, mode=%s, locations=%d, time=%.4fs",
                result.status.value, result.execution_mode.value,
                len(result.ranked_locations), result.execution_time_seconds,
            )
            if result.mutation_stats:
                ms = result.mutation_stats
                logger.info(
                    "Mutation stats: generated=%d selected=%d evaluated=%d "
                    "(gen=%.4fs, val=%.4fs)",
                    ms.generated_mutants, ms.selected_mutants,
                    ms.evaluated_mutants, ms.generation_time_seconds,
                    ms.validation_time_seconds,
                )

            self._write_json(run_dir / "results.json", _result_record(result, rank))
            logger.info("Artifacts written to %s", run_dir)
            return result
        finally:
            close_logger(logger)

    @property
    def last_run_dir(self) -> Path:
        return self._output_dir

    @staticmethod
    def _write_json(path: Path, payload: Dict[str, Any]) -> None:
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


# ===========================================================================
# Evaluation runner (the `evaluate-localization` command, Task 5)
# ===========================================================================

@dataclass
class TechniqueSpec:
    """One column of the comparison: a named localization configuration."""

    name: str
    mode: str
    metric: str = "ochiai"
    mbfl_technique: str = "metallaxis"
    mutation_strategy: str = "random"
    budget: Optional[int] = None
    alpha: Optional[float] = None


@dataclass
class LocalizationEvalConfig:
    """Parsed configuration for a fault-localization comparison run."""

    backend: str = "fauxpy"
    simulated: bool = True
    seed: int = 42
    budget: int = 100
    alpha: float = 0.6
    top_n: Optional[int] = None
    workdir: str = "workspace"
    bugsinpy_home: Optional[str] = None
    timeout_seconds: float = 600.0
    output_dir: Path = Path("runs/assignment02")
    bugs: List[Dict[str, Any]] = field(default_factory=list)
    techniques: List[TechniqueSpec] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "LocalizationEvalConfig":
        techniques = [
            TechniqueSpec(
                name=str(t["name"]),
                mode=str(t["mode"]),
                metric=str(t.get("metric", "ochiai")),
                mbfl_technique=str(t.get("mbfl_technique", "metallaxis")),
                mutation_strategy=str(t.get("mutation_strategy", "random")),
                budget=t.get("budget"),
                alpha=t.get("alpha"),
            )
            for t in data.get("techniques", [])
        ]
        return cls(
            backend=str(data.get("backend", "fauxpy")),
            simulated=bool(data.get("simulated", True)),
            seed=int(data.get("seed", 42)),
            budget=int(data.get("budget", 100)),
            alpha=float(data.get("alpha", 0.6)),
            top_n=data.get("top_n"),
            workdir=str(data.get("workdir", "workspace")),
            bugsinpy_home=data.get("bugsinpy_home"),
            timeout_seconds=float(data.get("timeout_seconds", 600.0)),
            output_dir=Path(data.get("output_dir", "runs/assignment02")),
            bugs=list(data.get("bugs", [])),
            techniques=techniques,
        )

    @classmethod
    def load(cls, path: Path) -> "LocalizationEvalConfig":
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"Evaluation config not found: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        config = cls.from_dict(data)
        if not config.bugs:
            raise ValueError(f"Config {path} lists no bugs to evaluate.")
        if not config.techniques:
            raise ValueError(f"Config {path} lists no techniques to compare.")
        return config

    def to_dict(self) -> Dict[str, Any]:
        return {
            "backend": self.backend,
            "simulated": self.simulated,
            "seed": self.seed,
            "budget": self.budget,
            "alpha": self.alpha,
            "top_n": self.top_n,
            "workdir": self.workdir,
            "bugsinpy_home": self.bugsinpy_home,
            "timeout_seconds": self.timeout_seconds,
            "output_dir": str(self.output_dir),
            "bugs": self.bugs,
            "techniques": [t.__dict__ for t in self.techniques],
        }


class LocalizationEvaluationRunner:
    """Runs a bugs x techniques comparison and writes Task 5 artifacts."""

    def run(self, config: LocalizationEvalConfig) -> Dict[str, Any]:
        """Execute the comparison and return the comparison summary dict."""
        run_dir = allocate_run_dir(Path(config.output_dir))
        logger = build_run_logger(run_dir.name, run_dir / "execution.log")
        try:
            logger.info("Fault-localization evaluation %s", run_dir.name)
            logger.info("Backend=%s simulated=%s seed=%s",
                        config.backend, config.simulated, config.seed)
            logger.info("Bugs=%d techniques=%d",
                        len(config.bugs), len(config.techniques))

            self._write_json(run_dir / "config.json", {
                "run_id": run_dir.name,
                "framework_version": __version__,
                "created_at": _utc_now_iso(),
                "environment": _environment(),
                "config": config.to_dict(),
            })

            localizer = get_localizer(config.backend, logger=logger)
            per_result: List[Dict[str, Any]] = []
            # technique name -> list of ranks (one per bug, order-aligned).
            ranks_by_technique: Dict[str, List[Optional[int]]] = {
                t.name: [] for t in config.techniques
            }

            for bug in config.bugs:
                project, bug_id = str(bug["project"]), int(bug["bug_id"])
                gt = _ground_truth(project, bug_id) if config.simulated else None
                logger.info("-" * 60)
                logger.info(
                    "Bug %s#%s (ground truth: %s)", project, bug_id,
                    "catalog" if gt else "derived from developer diff after run",
                )
                for tech in config.techniques:
                    record = self._run_technique(
                        localizer, config, project, bug_id, gt, tech, logger
                    )
                    per_result.append(record)
                    ranks_by_technique[tech.name].append(record["faulty_line_rank"])

            summary = self._build_summary(config, ranks_by_technique)
            self._write_json(run_dir / "results.json", {
                "run_id": run_dir.name,
                "created_at": _utc_now_iso(),
                "results": per_result,
            })
            self._write_json(run_dir / "comparison_summary.json", summary)
            (run_dir / "README.md").write_text(
                self._render_readme(config, summary, run_dir.name),
                encoding="utf-8",
            )
            logger.info("Comparison summary and README written to %s", run_dir)
            summary["run_dir"] = str(run_dir)
            return summary
        finally:
            close_logger(logger)

    # -- Per-technique execution -------------------------------------------

    def _run_technique(
        self, localizer, config: LocalizationEvalConfig, project: str,
        bug_id: int, gt, tech: TechniqueSpec, logger,
    ) -> Dict[str, Any]:
        request = LocalizationRequest(
            project=project, bug_id=bug_id, backend=config.backend,
            mode=LocalizationMode(tech.mode), metric=tech.metric,
            mbfl_technique=tech.mbfl_technique,
            mutation_strategy=tech.mutation_strategy,
            budget=tech.budget if tech.budget is not None else config.budget,
            alpha=tech.alpha if tech.alpha is not None else config.alpha,
            seed=config.seed, top_n=config.top_n, simulated=config.simulated,
            workdir=config.workdir,
            bugsinpy_home=config.bugsinpy_home,
            timeout_seconds=config.timeout_seconds,
        )
        try:
            result = localizer.localize(request)
        except LocalizationError as exc:
            logger.error("  %-38s ERROR: %s", tech.name, exc)
            return {
                "technique": tech.name, "project": project, "bug_id": bug_id,
                "status": Status.ERROR.value, "faulty_line_rank": None,
                "top_k": {f"top_{k}": False for k in _TOPK}, "error": str(exc),
            }
        if not config.simulated:
            gt, provenance = _developer_ground_truth(
                result, project, bug_id, config.bugsinpy_home,
                config.timeout_seconds,
            )
            result.metadata["ground_truth_provenance"] = provenance
        rank = rank_of_faulty_line(result.ranked_locations, gt) if gt else None
        record = _result_record(result, rank)
        record["technique"] = tech.name
        ms = result.mutation_stats
        logger.info(
            "  %-38s rank=%s time=%.4fs%s",
            tech.name, rank, result.execution_time_seconds,
            f" mutants={ms.selected_mutants}/{ms.generated_mutants}" if ms else "",
        )
        return record

    # -- Summary + README ---------------------------------------------------

    def _build_summary(
        self, config: LocalizationEvalConfig,
        ranks_by_technique: Dict[str, List[Optional[int]]],
    ) -> Dict[str, Any]:
        techniques = []
        for tech in config.techniques:
            ranks = ranks_by_technique[tech.name]
            resolved = [r for r in ranks if r is not None]
            techniques.append({
                "name": tech.name,
                "mode": tech.mode,
                "ranks": ranks,
                "mean_rank": (sum(resolved) / len(resolved)) if resolved else None,
                "best_rank": min(resolved) if resolved else None,
                "localized": len(resolved),
                "accuracy": {
                    f"top_{k}": round(accuracy_at_k(ranks, k), 3) for k in _TOPK
                },
            })
        return {
            "backend": config.backend,
            "execution_mode": "simulated" if config.simulated else "real",
            "seed": config.seed,
            "bugs": [f"{b['project']}#{b['bug_id']}" for b in config.bugs],
            "techniques": techniques,
        }

    def _render_readme(
        self, config: LocalizationEvalConfig, summary: Dict[str, Any], run_id: str
    ) -> str:
        bugs = summary["bugs"]
        header = ["| Technique | " + " | ".join(bugs) + " | Top-1 | Top-5 | Top-10 |"]
        header.append("| --- |" + " --- |" * (len(bugs) + 3))
        rows = []
        for tech in summary["techniques"]:
            ranks = " | ".join(
                str(r) if r is not None else "—" for r in tech["ranks"]
            )
            acc = tech["accuracy"]
            rows.append(
                f"| {tech['name']} | {ranks} | "
                f"{acc['top_1']} | {acc['top_5']} | {acc['top_10']} |"
            )
        table = "\n".join(header + rows)
        return _README_TEMPLATE.format(
            run_id=run_id,
            mode=summary["execution_mode"],
            seed=summary["seed"],
            bug_list="\n".join(f"- `{b}`" for b in bugs),
            table=table,
        )

    @staticmethod
    def _write_json(path: Path, payload: Dict[str, Any]) -> None:
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


_README_TEMPLATE = """# Assignment 2 - Fault Localization Evaluation ({run_id})

Auto-generated by `apr_framework evaluate-localization`.

- **Backend:** FauxPy (execution mode: **{mode}**, seed: {seed})
- **Ground truth:** developer-changed location(s), derived after localization
  from the real BugsInPy buggy-to-fixed Git diff (catalog only in simulation).
- **Metric reported:** rank of the actual faulty line (lower is better; `—`
  means the faulty line was not localized), plus Top-k accuracy across the bugs.

## Bugs evaluated

{bug_list}

## Comparison

{table}

## How to read this

Each column under a bug is the **rank of the faulty line** in that technique's
ranked output. Top-*k* accuracy is the fraction of bugs whose faulty line landed
in the top *k*.

The techniques compared are the baseline FauxPy SBFL/MBFL, the two Assignment 2
SBFL metric extensions (Kulczynski2 and the custom metric), MBFL with the
random budget-based mutant-selection strategy, and the hybrid SBFL+MBFL method.
See the top-level `README.md` (Assignment 2 section) for the discussion of *what
changed, whether the extensions improved results, and why*.

> Note: in **simulated** mode the spectrum and mutants are synthesised
> deterministically from the offline catalog (FauxPy/BugsInPy not required), so
> these numbers illustrate the *machinery and relative behaviour* of the
> techniques rather than real coverage on the real projects.
"""
