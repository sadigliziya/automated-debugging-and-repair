"""Smoke tests for the CLI, exercising the argparse dispatch."""

from __future__ import annotations

import json

from apr_framework.models import (
    CheckoutResult,
    ExecutionMode,
    TestResult as StructuredTestResult,
)
from apr_framework.cli import main


def test_list_benchmarks(capsys):
    assert main(["list-benchmarks"]) == 0
    out = capsys.readouterr().out
    assert "bugsinpy" in out


def test_bugsinpy_list_projects(capsys):
    assert main(["bugsinpy", "--simulated", "list-projects"]) == 0
    assert "pandas" in capsys.readouterr().out


def test_bugsinpy_list_bugs(capsys):
    assert main(["bugsinpy", "--simulated", "list-bugs", "cookiecutter"]) == 0
    assert "4 bugs" in capsys.readouterr().out


def test_bugsinpy_test_output_shape(capsys):
    assert main(["bugsinpy", "--simulated", "test", "thefuck", "25"]) == 0
    out = capsys.readouterr().out
    assert "Project: thefuck" in out
    assert "Failing: 1" in out
    assert "Passing: 4" in out


def test_bugsinpy_unknown_project_returns_error(capsys):
    assert main(["bugsinpy", "--simulated", "list-bugs", "nope"]) == 2


def test_bugsinpy_cli_propagates_invalid_test_run(monkeypatch, tmp_path, capsys):
    class Benchmark:
        def checkout(self, project, bug_id, workdir):
            return CheckoutResult(
                project, bug_id, True, str(tmp_path / project), ExecutionMode.REAL
            )

        def prepare(self, project, bug_id, workdir):
            return True

        def run_tests(self, project, bug_id, workdir):
            return StructuredTestResult(
                project, bug_id, 0, 0, 0, mode=ExecutionMode.REAL,
                returncode=4, stderr="collection failed",
                execution_error="test command exited with code 4",
            )

    monkeypatch.setattr("apr_framework.cli._make_benchmark", lambda args: Benchmark())
    code = main([
        "bugsinpy", "test", "cookiecutter", "3",
        "--workdir", str(tmp_path),
    ])
    assert code == 1
    assert "collection failed" in capsys.readouterr().err


def test_bugsinpy_cli_propagates_checkout_failure(monkeypatch, tmp_path):
    class Benchmark:
        def checkout(self, project, bug_id, workdir):
            return CheckoutResult(
                project, bug_id, False, str(tmp_path / project),
                ExecutionMode.REAL, message="clone failed", returncode=128,
            )

    monkeypatch.setattr("apr_framework.cli._make_benchmark", lambda args: Benchmark())
    assert main([
        "bugsinpy", "test", "cookiecutter", "3",
        "--workdir", str(tmp_path),
    ]) == 1


def test_evaluate_end_to_end(tmp_path, capsys):
    config = {
        "benchmark": "bugsinpy",
        "workdir": str(tmp_path / "workspace"),
        "runs_dir": str(tmp_path / "runs"),
        "seed": 1234,
        "repair": {"strategy": "dummy", "correct_probability": 1.0},
        "bugs": [{"project": "cookiecutter", "bug_id": 3}],
    }
    config_path = tmp_path / "evaluation.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")

    assert main(["evaluate", "--config", str(config_path)]) == 0
    run_dirs = list((tmp_path / "runs").glob("run_*"))
    assert len(run_dirs) == 1
    assert (run_dirs[0] / "results.json").is_file()
