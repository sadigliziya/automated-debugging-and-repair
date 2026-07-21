"""Assignment 5 deterministic tests; all LLM responses are scripted."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apr_framework.interfaces.fault_localization import FaultLocation
from apr_framework.interfaces.repair import RepairContext
from apr_framework.llm import LLMClientError, ScriptedLLMClient
from apr_framework.localization import available_backends
from apr_framework.localization.base import LocalizationError
from apr_framework.localization.llm_adapter import LLMFaultLocalizer
from apr_framework.models import BugInfo, ExecutionMode, TestResult as APRTestResult
from apr_framework.repair.llm_assessor import AssessmentOptions, LLMPatchAssessor
from apr_framework.repair.llm_repair import LLMRepair, LLMRepairOptions
from apr_framework.repair.retrieval import (
    RetrievalError, StaticProjectRetriever, parse_retrieval_request,
)
from apr_framework.repair.validator import make_diff
from apr_framework.evaluation.full_llm_runner import FullLLMEvalConfig, FullLLMEvaluationRunner


BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"


@pytest.fixture
def project(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/module.py").write_text(
        "class Calculator:\n"
        "    def add(self, a, b):\n        return a - b\n\n"
        "async def fetch(value):\n    return value\n\n"
        "def duplicate():\n    return 1\n\n"
        "def use(calc):\n    return calc.add(1, 2)\n",
        encoding="utf-8",
    )
    (tmp_path / "pkg/other.py").write_text(
        "def duplicate():\n    return 2\n\nvalue = duplicate()\n",
        encoding="utf-8",
    )
    (tmp_path / "pkg/broken.py").write_text("def broken(:\n", encoding="utf-8")
    tests = tmp_path / "tests"; tests.mkdir()
    (tests / "test_module.py").write_text(
        "def test_add():\n    assert True\n", encoding="utf-8"
    )
    return tmp_path


def test_llm_fl_backend_registered():
    assert "llm" in available_backends()


def test_llm_fl_parses_valid_locations_and_preserves_order(project):
    response = json.dumps({"locations": [
        {"file": "pkg/module.py", "line": 3, "score": 0.9, "reason": "wrong operator"},
        {"file": "pkg/other.py", "line": 1, "score": 0.4, "reason": "secondary"},
    ]})
    rows = LLMFaultLocalizer.parse_locations(response, project)
    assert [(item.file, item.line, item.score) for item in rows] == [
        ("pkg/module.py", 3, 0.9), ("pkg/other.py", 1, 0.4)
    ]
    assert rows[0].technique == "llm-fl"


def test_llm_fl_deduplicates_and_rejects_invalid_rows(project):
    response = json.dumps({"locations": [
        {"file": "pkg/module.py", "line": 3, "score": 0.8},
        {"file": "pkg/module.py", "line": 3, "score": 0.7},
        {"file": "pkg/module.py", "line": 999, "score": 0.6},
        {"file": "missing.py", "line": 1, "score": 0.5},
        {"file": "../escape.py", "line": 1, "score": 0.5},
        {"file": "tests/test_module.py", "line": 1, "score": 1.0},
        {"file": "pkg/other.py", "line": 1, "score": 2.0},
    ]})
    rows = LLMFaultLocalizer.parse_locations(response, project)
    assert len(rows) == 1 and rows[0].line == 3


@pytest.mark.parametrize("response", ["", "not-json", "{}", '{"locations":[]}'])
def test_llm_fl_fails_explicitly_without_usable_ranking(project, response):
    with pytest.raises(LocalizationError):
        LLMFaultLocalizer.parse_locations(response, project)


def test_llm_fl_accepts_one_json_fence(project):
    response = '```json\n{"locations":[{"file":"pkg/module.py","line":3,"score":1}]}\n```'
    assert LLMFaultLocalizer.parse_locations(response, project)[0].line == 3


def test_retrieval_function_method_async_class_and_usages(project):
    tools = StaticProjectRetriever(project, max_results=10)
    method = tools.execute("get_function_definition", "add")
    assert method["status"] == "found" and "def add" in method["items"][0]["source"]
    async_result = tools.execute("get_function_definition", "fetch")
    assert async_result["items"][0]["kind"] == "async-function"
    klass = tools.execute("get_class_definition", "Calculator")
    assert "class Calculator" in klass["items"][0]["source"]
    usages = tools.execute("find_usages", "add")
    assert any(item["line"] == 12 for item in usages["items"])


def test_retrieval_duplicate_missing_syntax_and_limits(project):
    tools = StaticProjectRetriever(project, max_results=1, snippet_limit=30)
    duplicate = tools.execute("get_function_definition", "duplicate")
    assert duplicate["ambiguous"] is True and duplicate["truncated"] is True
    missing = tools.execute("get_class_definition", "Missing")
    assert missing["status"] == "not-found"
    assert "pkg/broken.py" in missing["syntax_errors"]


@pytest.mark.parametrize("tool,name", [
    ("shell", "x"), ("get_function_definition", "../x"),
    ("find_usages", "x; rm"),
])
def test_retrieval_rejects_unsupported_or_malicious_input(project, tool, name):
    with pytest.raises(RetrievalError):
        StaticProjectRetriever(project).execute(tool, name)


def test_retrieval_protocol_strict_parsing():
    request = parse_retrieval_request('RETRIEVE: get_function_definition("add")')
    assert request.tool == "get_function_definition" and request.name == "add"
    assert parse_retrieval_request("not a retrieval") is None
    with pytest.raises(RetrievalError):
        parse_retrieval_request('RETRIEVE: os.system("whoami")')
    with pytest.raises(RetrievalError):
        parse_retrieval_request('RETRIEVE: find_usages("../secret")')


def _assessment_context(root):
    (root / "mod.py").write_text(BUGGY, encoding="utf-8")
    (root / "test_mod.py").write_text("def test_add():\n    assert add(1,2)==3\n", encoding="utf-8")
    return RepairContext(
        bug=BugInfo(project="fixture", bug_id=1, test_file="test_mod.py"),
        workdir=root,
    )


def _patch(candidate_id, correct=False, rank=1):
    return {
        "candidate": {
            "candidate_id": candidate_id, "file": "mod.py", "line": 2,
            "diff": make_diff(BUGGY.splitlines(), FIXED.splitlines(), "mod.py"),
        },
        "plausible": True, "correct": correct,
        "generation_rank": candidate_id, "ranked_rank": rank,
    }


def test_assessor_parses_valid_and_rejects_invalid_scores():
    assert LLMPatchAssessor.parse_assessment(
        '{"score":0.75,"rationale":"fixes the operator"}'
    ) == (0.75, "fixes the operator")
    for response in ('{"score":2,"rationale":"bad"}', "not json", '{"score":0.5}'):
        with pytest.raises(ValueError):
            LLMPatchAssessor.parse_assessment(response)


def test_assessor_reranks_stably_and_preserves_ranks(tmp_path):
    context = _assessment_context(tmp_path)
    report = {"patches": [_patch(1, correct=False, rank=1), _patch(2, correct=True, rank=2)]}
    client = ScriptedLLMClient([
        '{"score":0.2,"rationale":"weak"}',
        '{"score":0.9,"rationale":"semantic fix"}',
    ])
    assessed = LLMPatchAssessor(
        AssessmentOptions(model="scripted"), client=client
    ).assess_report(context, report)
    assert assessed["assessment"]["correct_patch_rank_before"] == 2
    assert assessed["assessment"]["correct_patch_rank_after"] == 1
    assert report["patches"][1]["rank_after_assessment"] == 1
    assert assessed["assessment"]["stores_chain_of_thought"] is False


def test_assessor_stable_ties_api_errors_and_empty_list(tmp_path):
    context = _assessment_context(tmp_path)
    ties = {"patches": [_patch(1, rank=1), _patch(2, rank=2)]}
    LLMPatchAssessor(
        AssessmentOptions(model="scripted"),
        client=ScriptedLLMClient([
            '{"score":0.5,"rationale":"same"}',
            '{"score":0.5,"rationale":"same"}',
        ]),
    ).assess_report(context, ties)
    assert [item["rank_after_assessment"] for item in ties["patches"]] == [1, 2]

    errors = {"patches": [_patch(1)]}
    LLMPatchAssessor(
        AssessmentOptions(model="scripted"),
        client=ScriptedLLMClient([LLMClientError("offline")]),
    ).assess_report(context, errors)
    assert errors["patches"][0]["assessment"]["score"] == 0.0
    assert errors["patches"][0]["assessment"]["favorable_default"] is False

    empty = {"patches": []}
    LLMPatchAssessor(
        AssessmentOptions(model="scripted"), client=ScriptedLLMClient([])
    ).assess_report(context, empty)
    assert empty["assessment"]["query_count"] == 0


class FixtureBenchmark:
    timeout_seconds = 5.0


class PassingValidator:
    def __init__(self, *args):
        pass

    def validate(self, candidate, patched_source, developer_diff):
        return True, True, 1, 1, "", {
            "execution_mode": "real", "isolation": "fixture",
            "failing_tests": {"total": 1, "passed": 1},
            "regression_tests": {"total": 1, "passed": 1},
        }


def _retrieval_context(root):
    (root / "mod.py").write_text(BUGGY + "\ndef caller():\n    return add(1, 2)\n", encoding="utf-8")
    diff = make_diff(BUGGY.splitlines(), FIXED.splitlines(), "mod.py")
    return RepairContext(
        bug=BugInfo(project="fixture", bug_id=1), workdir=root,
        test_result=APRTestResult(
            project="fixture", bug_id=1, total=1, passed=0, failed=1,
            mode=ExecutionMode.REAL, raw_output="AssertionError", returncode=1,
        ),
        fault_locations=[FaultLocation(
            file="mod.py", line=2, score=1.0, technique="llm-fl"
        )],
        oracle_patch=diff, benchmark=FixtureBenchmark(),
        artifact_dir=root / "artifacts",
        localization_provenance={"backend": "llm"},
    ), diff


def test_retrieval_loop_multiple_calls_then_patch(tmp_path):
    context, diff = _retrieval_context(tmp_path)
    client = ScriptedLLMClient([
        'RETRIEVE: get_function_definition("add")',
        'RETRIEVE: find_usages("add")', diff,
    ])
    result = LLMRepair(
        LLMRepairOptions(
            model="scripted", query_budget=3, retries=0,
            retrieval_budget=2, max_patch_candidates=1,
        ), client=client, validator_factory=PassingValidator,
    ).repair(context)
    assert result.applied
    assert result.details["llm"]["retrieval_steps"] == 2
    assert result.details["llm"]["retrieval_stop_reason"] == "patch-produced"
    assert [item["tool"] for item in result.details["llm"]["retrieval_trace"]] == [
        "get_function_definition", "find_usages"
    ]
    assert "RETRIEVAL_RESULT" in client.calls[1]["messages"][-1]["content"]


def test_retrieval_budget_exhaustion_and_patch_without_retrieval(tmp_path):
    context, diff = _retrieval_context(tmp_path)
    exhausted = LLMRepair(
        LLMRepairOptions(
            model="scripted", query_budget=3, retries=0, retrieval_budget=1,
        ),
        client=ScriptedLLMClient([
            'RETRIEVE: find_usages("add")', 'RETRIEVE: find_usages("add")'
        ]), validator_factory=PassingValidator,
    ).repair(context)
    assert exhausted.details["stop_reason"] == "retrieval-budget-exhausted"

    direct = LLMRepair(
        LLMRepairOptions(
            model="scripted", query_budget=1, retries=0, retrieval_budget=2,
        ), client=ScriptedLLMClient([diff]), validator_factory=PassingValidator,
    ).repair(context)
    assert direct.applied and direct.details["llm"]["retrieval_steps"] == 0
    assert direct.details["llm"]["retrieval_stop_reason"] == (
        "patch-produced-without-retrieval"
    )


def test_cli_exposes_complete_a5_pipeline():
    from apr_framework.cli import build_parser

    args = build_parser().parse_args([
        "repair", "--project", "p", "--bug", "1", "--fl-backend", "llm",
        "--technique", "llm", "--retrieval-budget", "3", "--assess",
    ])
    assert args.fl_backend == "llm" and args.technique == "llm"
    assert args.retrieval_budget == 3 and args.assess is True


def test_a5_evaluation_config_requires_two_bugs_and_retrieval(tmp_path):
    valid = tmp_path / "valid.json"
    valid.write_text(json.dumps({
        "bugs": [
            {"project": "PySnooper", "bug_id": 3},
            {"project": "thefuck", "bug_id": 25},
        ],
        "retrieval_budget": 2,
    }), encoding="utf-8")
    config = FullLLMEvalConfig.load(valid)
    assert len(config.bugs) == 2 and config.retrieval_budget == 2

    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps({
        "bugs": [{"project": "PySnooper", "bug_id": 3}],
        "retrieval_budget": 0,
    }), encoding="utf-8")
    with pytest.raises(ValueError):
        FullLLMEvalConfig.load(invalid)


def test_a5_aggregate_records_full_pipeline_metrics():
    aggregate = FullLLMEvaluationRunner._aggregate([{
        "project": "fixture", "bug_id": 1, "status": "success",
        "suspicious_lines": [{"file": "mod.py", "line": 2}],
        "llm": {"retrieval_steps": 2},
        "candidates_total": 3, "plausible_count": 2, "correct_count": 1,
        "total_time_seconds": 1.25,
    }])
    assert aggregate["pipeline"].startswith("llm-fl")
    assert aggregate["llm_fl_locations"] == 1
    assert aggregate["retrieval_steps"] == 2
    assert aggregate["correct"] == 1


def test_cli_exposes_a5_evaluation_command():
    from apr_framework.cli import build_parser

    args = build_parser().parse_args(["evaluate-full-llm"])
    assert args.command == "evaluate-full-llm"
