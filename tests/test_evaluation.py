"""Tests for the evaluation runner and its artifacts."""

from __future__ import annotations

import json
from pathlib import Path

from apr_framework.config import BugSelection, EvaluationConfig
from apr_framework.evaluation.runner import DefaultEvaluationRunner, allocate_run_dir


def make_config(tmp_path: Path, probability: float = 1.0) -> EvaluationConfig:
    return EvaluationConfig(
        benchmark="bugsinpy",
        bugs=[
            BugSelection("cookiecutter", 3),
            BugSelection("PySnooper", 3),
            BugSelection("thefuck", 25),
        ],
        workdir=tmp_path / "workspace",
        runs_dir=tmp_path / "runs",
        seed=1234,
        correct_probability=probability,
    )


def test_run_creates_expected_artifacts(tmp_path):
    config = make_config(tmp_path)
    summary = DefaultEvaluationRunner().run(config)

    run_dir = config.runs_dir / summary.run_id
    assert (run_dir / "config.json").is_file()
    assert (run_dir / "results.json").is_file()
    assert (run_dir / "execution.log").is_file()


def test_results_json_is_structured(tmp_path):
    config = make_config(tmp_path, probability=1.0)
    summary = DefaultEvaluationRunner().run(config)

    results = json.loads(
        (config.runs_dir / summary.run_id / "results.json").read_text()
    )
    assert results["run_id"] == summary.run_id
    assert results["totals"]["bugs"] == 3
    # With probability 1.0 every catalogued bug should be "fixed".
    assert results["totals"]["fixed"] == 3
    assert len(results["evaluations"]) == 3
    first = results["evaluations"][0]
    for key in ("project", "bug_id", "status", "checkout",
                "test_before", "repair", "test_after", "fixed"):
        assert key in first


def test_no_fixes_when_probability_zero(tmp_path):
    config = make_config(tmp_path, probability=0.0)
    summary = DefaultEvaluationRunner().run(config)
    assert summary.fixed == 0


def test_run_ids_increment(tmp_path):
    runs_dir = tmp_path / "runs"
    first = allocate_run_dir(runs_dir)
    second = allocate_run_dir(runs_dir)
    assert first.name == "run_001"
    assert second.name == "run_002"
