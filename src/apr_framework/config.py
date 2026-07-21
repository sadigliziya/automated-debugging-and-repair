"""Configuration loading for evaluation runs.

The set of bugs to evaluate (and repair parameters) is *configurable through a
config file* rather than hard-coded, so experiments are reproducible and easy to
change. We use JSON to stay dependency-free and to keep the config format
identical to the ``config.json`` artifact written for each run.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List


@dataclass(frozen=True)
class BugSelection:
    """A single (project, bug_id) entry from the config file."""

    project: str
    bug_id: int


@dataclass
class EvaluationConfig:
    """Parsed configuration for an evaluation run.

    Attributes:
        benchmark: Benchmark identifier (e.g. ``"bugsinpy"``).
        bugs: The bugs to evaluate.
        workdir: Directory into which bugs are checked out.
        runs_dir: Root directory under which per-run artifact folders are made.
        seed: RNG seed, making the dummy repairer's coin flips reproducible.
        correct_probability: Probability the dummy repairer returns the correct
            (oracle) fix instead of "no fix".
        repair_strategy: Identifier of the repair component to use.
    """

    benchmark: str = "bugsinpy"
    bugs: List[BugSelection] = field(default_factory=list)
    workdir: Path = Path("workspace")
    runs_dir: Path = Path("runs")
    seed: int = 1234
    correct_probability: float = 0.5
    repair_strategy: str = "dummy"
    timeout_seconds: float = 600.0

    def to_dict(self) -> Dict[str, Any]:
        """Return a JSON-serialisable representation (used for ``config.json``)."""
        return {
            "benchmark": self.benchmark,
            "workdir": str(self.workdir),
            "runs_dir": str(self.runs_dir),
            "seed": self.seed,
            "timeout_seconds": self.timeout_seconds,
            "repair": {
                "strategy": self.repair_strategy,
                "correct_probability": self.correct_probability,
            },
            "bugs": [
                {"project": b.project, "bug_id": b.bug_id} for b in self.bugs
            ],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EvaluationConfig":
        """Build a config from a parsed JSON dictionary."""
        repair = data.get("repair", {})
        bugs = [
            BugSelection(project=str(b["project"]), bug_id=int(b["bug_id"]))
            for b in data.get("bugs", [])
        ]
        return cls(
            benchmark=str(data.get("benchmark", "bugsinpy")),
            bugs=bugs,
            workdir=Path(data.get("workdir", "workspace")),
            runs_dir=Path(data.get("runs_dir", "runs")),
            seed=int(data.get("seed", 1234)),
            correct_probability=float(repair.get("correct_probability", 0.5)),
            repair_strategy=str(repair.get("strategy", "dummy")),
            timeout_seconds=float(data.get("timeout_seconds", 600.0)),
        )

    @classmethod
    def load(cls, path: Path) -> "EvaluationConfig":
        """Load and validate a config from a JSON file.

        Raises:
            FileNotFoundError: If ``path`` does not exist.
            ValueError: If the file is not valid JSON or lists no bugs.
        """
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"Config file not found: {path}")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:  # pragma: no cover - defensive
            raise ValueError(f"Invalid JSON in config {path}: {exc}") from exc
        config = cls.from_dict(data)
        if not config.bugs:
            raise ValueError(f"Config {path} lists no bugs to evaluate.")
        return config
