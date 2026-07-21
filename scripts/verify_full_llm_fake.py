"""Credential-free deterministic smoke test for all Assignment 5 components."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from apr_framework.interfaces.fault_localization import FaultLocation
from apr_framework.interfaces.repair import RepairContext
from apr_framework.llm.client import ScriptedLLMClient
from apr_framework.localization.llm_adapter import LLMFaultLocalizer
from apr_framework.models import BugInfo, ExecutionMode, TestResult as APRTestResult
from apr_framework.repair.llm_assessor import AssessmentOptions, LLMPatchAssessor
from apr_framework.repair.llm_repair import LLMRepair, LLMRepairOptions
from apr_framework.repair.validator import make_diff


BUGGY = "def add(a, b):\n    return a - b\n\ndef caller():\n    return add(1, 2)\n"
FIXED = "def add(a, b):\n    return a + b\n\ndef caller():\n    return add(1, 2)\n"


class FixtureBenchmark:
    timeout_seconds = 5.0


class PassingValidator:
    def __init__(self, *args):
        pass

    def validate(self, candidate, patched_source, developer_diff):
        return True, True, 1, 1, "", {
            "execution_mode": "real",
            "isolation": "deterministic-fixture",
            "failing_tests": {"total": 1, "passed": 1},
            "regression_tests": {"total": 1, "passed": 1},
        }


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="apr-a5-fake-") as raw:
        root = Path(raw)
        (root / "mod.py").write_text(BUGGY, encoding="utf-8")
        (root / "test_mod.py").write_text(
            "def test_add():\n    assert add(1, 2) == 3\n", encoding="utf-8"
        )

        locations = LLMFaultLocalizer.parse_locations(json.dumps({
            "locations": [{
                "file": "mod.py", "line": 2, "score": 0.95,
                "reason": "subtraction contradicts the failing addition test",
            }]
        }), root)
        assert len(locations) == 1
        assert (locations[0].file, locations[0].line, locations[0].score) == (
            "mod.py", 2, 0.95
        )

        developer_diff = make_diff(
            BUGGY.splitlines(), FIXED.splitlines(), "mod.py"
        )
        context = RepairContext(
            bug=BugInfo(project="fixture", bug_id=1, test_file="test_mod.py"),
            workdir=root,
            test_result=APRTestResult(
                project="fixture", bug_id=1, total=1, passed=0, failed=1,
                mode=ExecutionMode.REAL, raw_output="AssertionError", returncode=1,
            ),
            fault_locations=locations,
            oracle_patch=developer_diff,
            benchmark=FixtureBenchmark(),
            artifact_dir=root / "artifacts",
            localization_provenance={"backend": "llm", "execution_mode": "fixture"},
        )
        repair_client = ScriptedLLMClient([
            'RETRIEVE: get_function_definition("add")',
            'RETRIEVE: find_usages("add")',
            developer_diff,
        ])
        result = LLMRepair(
            LLMRepairOptions(
                model="scripted", query_budget=3, retries=0,
                retrieval_budget=2, candidate_budget=1,
                max_patch_candidates=1,
            ),
            client=repair_client,
            validator_factory=PassingValidator,
        ).repair(context)
        assert result.applied and result.is_correct_fix
        assert result.details["llm"]["retrieval_steps"] == 2

        assessor = LLMPatchAssessor(
            AssessmentOptions(model="scripted", query_budget=1),
            client=ScriptedLLMClient([
                '{"score":0.98,"rationale":"restores addition without overfitting"}'
            ]),
        )
        assessor.assess_report(context, result.details)
        assert result.details["assessment"]["correct_patch_rank_after"] == 1
        assert result.details["assessment"]["stores_chain_of_thought"] is False

    print("Assignment 5 fake-client full pipeline: ok")


if __name__ == "__main__":
    main()
