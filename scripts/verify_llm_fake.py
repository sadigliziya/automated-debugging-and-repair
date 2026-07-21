"""Credential-free deterministic smoke test for the Assignment 4 backend."""

from pathlib import Path
from tempfile import TemporaryDirectory

from apr_framework.interfaces.fault_localization import FaultLocation
from apr_framework.interfaces.repair import RepairContext
from apr_framework.llm import ScriptedLLMClient
from apr_framework.models import BugInfo, ExecutionMode, TestResult
from apr_framework.repair.llm_repair import LLMRepair, LLMRepairOptions
from apr_framework.repair.validator import make_diff


class Benchmark:
    timeout_seconds = 5.0


class Validator:
    def __init__(self, *args):
        pass

    def validate(self, candidate, patched_source, developer_diff):
        assert "return value + 1" in patched_source
        return True, True, 1, 1, "", {
            "execution_mode": "real", "isolation": "scripted-fixture",
            "failing_tests": {"total": 1, "passed": 1},
            "regression_tests": {"total": 1, "passed": 1},
        }


with TemporaryDirectory(prefix="apr-a4-fake-") as raw:
    root = Path(raw)
    buggy = "def increment(value):\n    return value - 1\n"
    fixed = "def increment(value):\n    return value + 1\n"
    (root / "module.py").write_text(buggy, encoding="utf-8")
    diff = make_diff(buggy.splitlines(), fixed.splitlines(), "module.py")
    context = RepairContext(
        bug=BugInfo(project="fixture", bug_id=1), workdir=root,
        test_result=TestResult(
            project="fixture", bug_id=1, total=1, passed=0, failed=1,
            mode=ExecutionMode.REAL, raw_output="AssertionError", returncode=1,
        ),
        fault_locations=[FaultLocation(
            file="module.py", line=2, score=1.0, technique="sbfl:ochiai"
        )],
        oracle_patch=diff, benchmark=Benchmark(), artifact_dir=root / "artifacts",
        localization_provenance={"source": "scripted-fixture"},
    )
    result = LLMRepair(
        LLMRepairOptions(model="scripted", retries=0, query_budget=1),
        client=ScriptedLLMClient([diff]), validator_factory=Validator,
    ).repair(context)
    assert result.applied and result.is_correct_fix
    assert result.details["llm"]["query_count"] == 1
    print("deterministic fake-client LLM repair: ok")
