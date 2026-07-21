"""Tests for the BugsInPy adapter (offline/simulated mode)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from apr_framework.benchmarks.bugsinpy.adapter import (
    BugsInPyBenchmark,
    BugsInPyExecutionError,
)
from apr_framework.benchmarks.bugsinpy.shell import (
    BugsInPyShell,
    ShellOutcome,
)
from apr_framework.models import ExecutionMode


def make_benchmark() -> BugsInPyBenchmark:
    return BugsInPyBenchmark(force_simulated=True)


def test_list_projects_is_sorted_and_nonempty():
    projects = make_benchmark().list_projects()
    assert "pandas" in projects
    assert "cookiecutter" in projects
    assert projects == sorted(projects, key=str.lower)


def test_list_bugs_returns_expected_range():
    bugs = make_benchmark().list_bugs("cookiecutter")
    assert bugs == [1, 2, 3, 4]


def test_list_bugs_unknown_project_raises():
    import pytest

    with pytest.raises(KeyError):
        make_benchmark().list_bugs("does-not-exist")


def test_get_bug_returns_metadata_for_selected_bug():
    bug = make_benchmark().get_bug("PySnooper", 3)
    assert bug.project == "PySnooper"
    assert bug.bug_id == 3
    assert bug.description  # detailed bug has a description


def test_checkout_and_tests_are_simulated(tmp_path):
    benchmark = make_benchmark()
    checkout = benchmark.checkout("thefuck", 25, tmp_path)
    assert checkout.success
    assert checkout.mode is ExecutionMode.SIMULATED

    result = benchmark.run_tests("thefuck", 25, tmp_path)
    assert result.total == 5
    assert result.failed == 1
    assert not result.success  # buggy checkout is red


def test_oracle_patch_available_for_selected_bugs():
    benchmark = make_benchmark()
    assert benchmark.oracle_patch("cookiecutter", 3) is not None
    assert benchmark.oracle_patch("pandas", 1) is None  # not catalogued in detail


class _FakeShell:
    def __init__(self, checkout=None, prepare=None, test=None):
        self.checkout_outcome = checkout or _outcome(0, "cloned")
        self.prepare_outcome = prepare or _outcome(0, "prepared")
        self.test_outcome = test or _outcome(0, "1 failed, 4 passed")
        self.checkout_workdir = None

    def is_available(self):
        return True

    def checkout(self, project, bug_id, workdir, fixed=False, timeout_seconds=None):
        self.checkout_workdir = workdir
        return self.checkout_outcome

    def compile(self, project_dir, timeout_seconds=None):
        return self.prepare_outcome

    def test(self, project_dir, timeout_seconds=None):
        return self.test_outcome


def _outcome(returncode, stdout="", stderr="", *, timed_out=False):
    return ShellOutcome(
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
        command=["bugsinpy-test"],
        duration_seconds=0.01,
        timed_out=timed_out,
    )


def _real_benchmark(shell):
    benchmark = BugsInPyBenchmark(timeout_seconds=3)
    benchmark._shell = shell
    return benchmark


def test_real_checkout_resolves_relative_path(tmp_path, monkeypatch):
    shell = _FakeShell()
    benchmark = _real_benchmark(shell)
    monkeypatch.chdir(tmp_path)
    result = benchmark.checkout("cookiecutter", 3, Path("relative-work"))
    assert result.success
    assert shell.checkout_workdir == (tmp_path / "relative-work").resolve()
    assert Path(result.workdir).is_absolute()


def test_real_checkout_preserves_failed_command(tmp_path):
    shell = _FakeShell(checkout=_outcome(2, stderr="clone failed"))
    result = _real_benchmark(shell).checkout("cookiecutter", 3, tmp_path)
    assert not result.success
    assert result.returncode == 2
    assert result.stderr == "clone failed"


def test_real_prepare_failure_is_not_ignored(tmp_path):
    shell = _FakeShell(prepare=_outcome(7, stderr="setup failed"))
    with pytest.raises(BugsInPyExecutionError, match="preparation failed"):
        _real_benchmark(shell).prepare("cookiecutter", 3, tmp_path)


@pytest.mark.parametrize(
    "outcome, expected_error",
    [
        (_outcome(0, stderr="Traceback: boom"), "zero tests"),
        (_outcome(4, stderr="collection failed"), "exited with code 4"),
        (_outcome(-1, stderr="partial", timed_out=True), "timed out"),
    ],
)
def test_real_test_failures_are_structured(tmp_path, outcome, expected_error):
    result = _real_benchmark(_FakeShell(test=outcome)).run_tests(
        "cookiecutter", 3, tmp_path
    )
    assert not result.valid
    assert expected_error in result.execution_error
    assert result.stderr == outcome.stderr


def test_real_test_success_is_structured(tmp_path):
    outcome = _outcome(
        0,
        "FAILED tests/test_x.py::test_bug\n1 failed, 4 passed in 0.12s",
    )
    result = _real_benchmark(_FakeShell(test=outcome)).run_tests(
        "cookiecutter", 3, tmp_path
    )
    assert result.valid
    assert (result.total, result.passed, result.failed) == (5, 4, 1)
    assert result.failing_tests == ["tests/test_x.py::test_bug"]
    assert result.returncode == 0
    assert result.command == ["bugsinpy-test"]


def test_pytest_exit_one_with_failures_is_a_valid_red_run(tmp_path):
    outcome = _outcome(
        1,
        "FAILED tests/test_x.py::test_bug\n1 failed, 2 passed in 0.12s",
    )
    result = _real_benchmark(_FakeShell(test=outcome)).run_tests(
        "cookiecutter", 3, tmp_path
    )
    assert result.valid
    assert not result.success
    assert result.returncode == 1


def test_shell_timeout_is_captured(monkeypatch, tmp_path):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], timeout=0.01, output="partial")

    monkeypatch.setattr(subprocess, "run", timeout)
    outcome = BugsInPyShell()._run(["slow"], cwd=tmp_path, timeout_seconds=0.01)
    assert outcome.timed_out
    assert outcome.returncode == -1
    assert outcome.stdout == "partial"
