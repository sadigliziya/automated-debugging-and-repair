"""Deterministic Assignment 4 tests; no test contacts GPT@RUB."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from apr_framework.interfaces.fault_localization import FaultLocation
from apr_framework.interfaces.repair import RepairContext
from apr_framework.llm import (
    LLMClientError, OpenAIChatClient, OpenAIRequestOptions, ScriptedLLMClient,
)
from apr_framework.models import BugInfo, ExecutionMode, TestResult as APRTestResult
from apr_framework.logging_utils import build_run_logger, close_logger
from apr_framework.repair.llm_patching import PatchParseError, parse_and_apply
from apr_framework.repair.llm_repair import LLMRepair, LLMRepairOptions
from apr_framework.repair.validator import make_diff


BUGGY = "def add(a, b):\n    return a - b\n"
BAD = "def add(a, b):\n    return a / b\n"
FIXED = "def add(a, b):\n    return a + b\n"


def diff_for(after: str, path: str = "mod.py") -> str:
    return make_diff(BUGGY.splitlines(), after.splitlines(), path)


class FakeBenchmark:
    timeout_seconds = 10.0


class ScriptedValidator:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.candidates = []

    def validate(self, candidate, patched_source, developer_diff):
        self.candidates.append((candidate, patched_source, developer_diff))
        plausible, correct = self.outcomes.pop(0)
        metadata = {
            "execution_mode": "real", "isolation": "git-worktree",
            "failing_tests": {
                "total": 1, "passed": 1 if plausible else 0,
                "failed": 0 if plausible else 1,
                "raw_output": "AssertionError: expected 3 but got -1",
            },
        }
        if plausible:
            metadata["regression_tests"] = {
                "total": 4, "passed": 4, "failed": 0, "raw_output": "4 passed"
            }
        return plausible, correct, int(plausible), 1, (
            "" if plausible else "initially failing tests still fail"
        ), metadata


@pytest.fixture
def repair_context(tmp_path):
    (tmp_path / "mod.py").write_text(BUGGY, encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_mod.py").write_text(
        "from mod import add\n\ndef test_add():\n    assert add(1, 2) == 3\n",
        encoding="utf-8",
    )
    return RepairContext(
        bug=BugInfo(
            project="fixture", bug_id=1, fixed_commit="fixed",
            test_file="tests/test_mod.py",
        ),
        workdir=tmp_path,
        test_result=APRTestResult(
            project="fixture", bug_id=1, total=1, passed=0, failed=1,
            failing_tests=["tests/test_mod.py::test_add"],
            mode=ExecutionMode.REAL,
            raw_output="test_add FAILED\nAssertionError: expected 3 but got -1\ntraceback frame",
            returncode=1,
        ),
        fault_locations=[FaultLocation(
            file="mod.py", line=2, score=0.91,
            function="add", technique="sbfl:ochiai",
        )],
        oracle_patch=diff_for(FIXED), benchmark=FakeBenchmark(),
        artifact_dir=tmp_path / "artifacts",
        localization_provenance={
            "source": "live-localization-result", "execution_mode": "real"
        },
    )


def options(**kwargs):
    values = {"model": "test-model", "retries": 0, "query_budget": 3}
    values.update(kwargs)
    return LLMRepairOptions(**values)


def repairer(responses, validator, **kwargs):
    return LLMRepair(
        options(**kwargs), client=ScriptedLLMClient(responses),
        validator_factory=lambda *args: validator, sleeper=lambda _: None,
    )


def test_prompt_baseline_has_required_target_but_no_enrichment(repair_context):
    engine = repairer([], ScriptedValidator([]))
    prompt, meta = engine.build_prompt(
        repair_context, repair_context.fault_locations[0]
    )
    assert "Project: fixture" in prompt
    assert "Source file: mod.py" in prompt
    assert "Suspicious line: 2" in prompt
    assert "Suspicious rank: 1" in prompt
    assert "Suspicious score: 0.910000" in prompt
    assert "return a - b" in prompt
    assert "Relevant failing-test source" not in prompt
    assert "Real failing-test output" not in prompt
    assert meta["enabled"] == []


def test_context_enrichments_are_independently_toggleable(repair_context):
    tests_only = repairer(
        [], ScriptedValidator([]), context=["failing-tests"]
    )
    prompt, meta = tests_only.build_prompt(
        repair_context, repair_context.fault_locations[0]
    )
    assert "def test_add" in prompt
    assert "AssertionError" not in prompt
    assert meta["failing_tests_included"] is True
    assert meta["error_traceback_included"] is False

    error_only = repairer(
        [], ScriptedValidator([]), context=["error-traceback"]
    )
    prompt, meta = error_only.build_prompt(
        repair_context, repair_context.fault_locations[0]
    )
    assert "AssertionError" in prompt
    assert "def test_add" not in prompt
    assert meta["failing_tests_included"] is False
    assert meta["error_traceback_included"] is True


def test_single_shot_parses_validates_and_records_candidate(repair_context):
    validator = ScriptedValidator([(True, True)])
    engine = repairer([f"```diff\n{diff_for(FIXED)}```"], validator)
    result = engine.repair(repair_context)
    assert result.applied and result.is_correct_fix
    assert result.patch == diff_for(FIXED)
    assert result.details["llm"]["query_count"] == 1
    assert result.details["candidates_total"] == 1
    assert result.details["stop_reason"] == "plausible-patch-found"
    assert result.details["fl_mode"] == "auto"
    assert validator.candidates[0][1] == FIXED
    assert (repair_context.artifact_dir / "candidate_diffs/candidate_0001.patch").is_file()


def test_iterative_loop_preserves_history_and_adds_test_feedback(repair_context):
    validator = ScriptedValidator([(False, False), (True, True)])
    client = ScriptedLLMClient([diff_for(BAD), diff_for(FIXED)])
    engine = LLMRepair(
        options(iterative=True, max_iterations=3), client=client,
        validator_factory=lambda *args: validator, sleeper=lambda _: None,
    )
    result = engine.repair(repair_context)
    assert result.applied and result.details["iteration_count"] == 2
    second = client.calls[1]["messages"]
    assert [message["role"] for message in second] == [
        "system", "user", "assistant", "user"
    ]
    assert "AssertionError" in second[-1]["content"]
    assert result.details["llm"]["conversation"][1]["feedback_type"] == "test-failure"


def test_iterative_malformed_response_gets_revision_request(repair_context):
    validator = ScriptedValidator([(True, True)])
    client = ScriptedLLMClient(["not a patch", diff_for(FIXED)])
    engine = LLMRepair(
        options(iterative=True), client=client,
        validator_factory=lambda *args: validator, sleeper=lambda _: None,
    )
    result = engine.repair(repair_context)
    assert result.applied
    assert result.details["llm"]["parsing_failures"][0]["status"] == "rejected"
    assert "rejected before validation" in client.calls[1]["messages"][-1]["content"]


def test_model_cannot_improve_stops_without_candidate(repair_context):
    result = repairer(
        ["CANNOT_IMPROVE"], ScriptedValidator([]), iterative=True
    ).repair(repair_context)
    assert not result.applied
    assert result.details["stop_reason"] == "model-cannot-improve"
    assert result.details["candidates_total"] == 0


def test_nonrecoverable_api_failure_is_recorded(repair_context):
    result = repairer(
        [LLMClientError("unsupported model")], ScriptedValidator([])
    ).repair(repair_context)
    assert result.details["stop_reason"] == "api-error"
    assert result.details["llm"]["queries"][0]["status"] == "error"


def test_transient_failure_retries_within_query_budget(repair_context):
    client = ScriptedLLMClient([
        LLMClientError("rate limit", transient=True), diff_for(FIXED)
    ])
    validator = ScriptedValidator([(True, True)])
    engine = LLMRepair(
        options(retries=1, query_budget=2), client=client,
        validator_factory=lambda *args: validator, sleeper=lambda _: None,
    )
    result = engine.repair(repair_context)
    assert result.applied
    assert result.details["llm"]["query_count"] == 2


@pytest.mark.parametrize("response", ["", "hello", "```python\npass\n```"])
def test_empty_or_malformed_response_is_not_a_candidate(repair_context, response):
    result = repairer([response], ScriptedValidator([])).repair(repair_context)
    assert result.details["candidates_total"] == 0
    assert result.details["plausible_count"] == 0
    assert result.details["llm"]["parsing_failures"] or result.details["stop_reason"] == "api-error"


def test_diff_rejects_unsafe_and_unexpected_paths(repair_context):
    unsafe = diff_for(FIXED).replace("a/mod.py", "a/../outside.py").replace(
        "b/mod.py", "b/../outside.py"
    )
    with pytest.raises(PatchParseError):
        parse_and_apply(unsafe, repair_context.workdir, allowed_files=["mod.py"])
    other = diff_for(FIXED).replace("mod.py", "tests/test_mod.py")
    with pytest.raises(PatchParseError):
        parse_and_apply(other, repair_context.workdir, allowed_files=["mod.py"])


def test_openai_client_rejects_missing_credentials_without_importing_sdk():
    with pytest.raises(LLMClientError, match="GPT_RUB_API_KEY"):
        OpenAIChatClient(api_key="", base_url="https://example.invalid")


class RecordingSDK:
    def __init__(self, failure=None):
        self.calls = []
        self.failure = failure
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self.create)
        )

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.failure is not None:
            raise self.failure
        return SimpleNamespace(
            model="provider-model",
            choices=[SimpleNamespace(
                message=SimpleNamespace(content="OK"), finish_reason="stop"
            )],
            usage=SimpleNamespace(
                prompt_tokens=3, completion_tokens=1, total_tokens=4
            ),
        )


def test_gpt_rub_request_shape_omits_rejected_optional_parameters():
    sdk = RecordingSDK()
    client = OpenAIChatClient(
        api_key="not-a-real-key", base_url="https://example.invalid",
        request_options=OpenAIRequestOptions(), sdk_client=sdk,
    )
    reply = client.complete(
        [{"role": "user", "content": "Reply with OK."}],
        model="configured", temperature=0, max_tokens=32,
        timeout_seconds=5,
    )
    assert sdk.calls == [{
        "model": "configured",
        "messages": [{"role": "user", "content": "Reply with OK."}],
        "stream": False,
        "timeout": 5,
    }]
    assert reply.content == "OK"
    assert reply.metadata == {
        "endpoint": "chat_completions",
        "token_limit_parameter": "none",
        "temperature_included": False,
        "stream": False,
    }


def test_provider_options_can_explicitly_enable_supported_parameters():
    sdk = RecordingSDK()
    client = OpenAIChatClient(
        api_key="not-a-real-key", base_url="https://example.invalid",
        request_options=OpenAIRequestOptions(
            token_limit_parameter="max_completion_tokens",
            include_temperature=True,
        ),
        sdk_client=sdk,
    )
    client.complete(
        [{"role": "user", "content": "x"}], model="m",
        temperature=0.25, max_tokens=64, timeout_seconds=7,
    )
    assert sdk.calls[0]["max_completion_tokens"] == 64
    assert sdk.calls[0]["temperature"] == 0.25
    assert "max_tokens" not in sdk.calls[0]


def test_arbitrary_bad_request_is_not_compatibility_retried():
    sdk = RecordingSDK(ValueError("400 Bad Request"))
    client = OpenAIChatClient(
        api_key="not-a-real-key", base_url="https://example.invalid",
        sdk_client=sdk,
    )
    with pytest.raises(LLMClientError, match="400 Bad Request") as caught:
        client.complete(
            [{"role": "user", "content": "x"}], model="m",
            temperature=0, max_tokens=32, timeout_seconds=5,
        )
    assert caught.value.transient is False
    assert len(sdk.calls) == 1


def test_request_policy_rejects_unknown_parameter_names():
    with pytest.raises(ValueError, match="token-limit"):
        OpenAIRequestOptions(token_limit_parameter="guess")


def test_nested_run_loggers_with_same_short_id_remain_isolated(tmp_path):
    parent_path = tmp_path / "parent" / "execution.log"
    child_path = tmp_path / "child" / "execution.log"
    parent = build_run_logger("run_001", parent_path)
    child = build_run_logger("run_001", child_path)
    try:
        parent.info("parent-after-child-opened")
        child.info("child-only")
    finally:
        close_logger(child)
        close_logger(parent)
    assert "parent-after-child-opened" in parent_path.read_text(encoding="utf-8")
    assert "child-only" not in parent_path.read_text(encoding="utf-8")
    assert "child-only" in child_path.read_text(encoding="utf-8")


def test_cli_exposes_a4_options():
    from apr_framework.cli import build_parser

    args = build_parser().parse_args([
        "repair", "--project", "p", "--bug", "1", "--technique", "llm",
        "--context", "failing-tests", "error-traceback", "--iterative",
        "--max-iterations", "4", "--query-budget", "5",
    ])
    assert args.technique == "llm"
    assert args.context == ["failing-tests", "error-traceback"]
    assert args.iterative and args.max_iterations == 4 and args.query_budget == 5


def test_a4_matrix_config_has_exact_required_cells():
    from apr_framework.evaluation.llm_repair_runner import LLMRepairEvalConfig

    cfg = LLMRepairEvalConfig.load(Path("config/assignment04_real_eval.json"))
    assert len(cfg.bugs) == 2
    assert set(cfg.fl_modes) == {"auto", "perfect"}
    assert {item["name"] for item in cfg.variants} == {
        "single-shot", "context-enriched", "iterative"
    }
    assert len(cfg.bugs) * len(cfg.fl_modes) * len(cfg.variants) == 12
    assert "api_key" not in str(cfg.to_dict()).lower()
