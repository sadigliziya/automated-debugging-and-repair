"""Assignment 4 LLM repair backend with context and iterative feedback."""

from __future__ import annotations

import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from ..interfaces.repair import RepairAlgorithm, RepairContext
from ..llm.client import LLMClient, LLMClientError, LLMReply, OpenAIChatClient
from ..llm.context import failing_test_bodies, source_region, truncate
from ..models import RepairResult
from .llm_patching import PatchParseError, parse_and_apply
from .models import CandidatePatch, PatchEvaluation
from .real_validator import RealPatchValidator
from .retrieval import (
    RetrievalError, StaticProjectRetriever, format_retrieval_result,
    parse_retrieval_request,
)
from .validator import perfect_locations_from_diff


@dataclass
class LLMRepairOptions:
    """Bounded configuration for single-shot and iterative LLM repair."""

    model: str = ""
    temperature: float = 0.0
    max_patch_candidates: int = 1
    request_timeout_seconds: float = 60.0
    retries: int = 2
    retry_backoff_seconds: float = 0.5
    query_budget: int = 3
    candidate_budget: int = 3
    max_output_tokens: int = 1200
    iterative: bool = False
    max_iterations: int = 3
    feedback_limit: int = 4000
    code_context_limit: int = 8000
    test_context_limit: int = 6000
    error_context_limit: int = 6000
    context: List[str] = field(default_factory=list)
    retrieval_budget: int = 0
    retrieval_max_results: int = 5
    retrieval_result_limit: int = 6000

    def normalized(self) -> "LLMRepairOptions":
        self.model = self.model or os.environ.get("GPT_RUB_MODEL", "")
        if not self.model:
            raise LLMClientError(
                "no model configured; pass --model or set GPT_RUB_MODEL"
            )
        if not 0.0 <= self.temperature <= 2.0:
            raise ValueError("temperature must be between 0 and 2")
        for name in (
            "max_patch_candidates", "query_budget", "candidate_budget",
            "max_iterations", "max_output_tokens", "feedback_limit",
            "code_context_limit", "test_context_limit", "error_context_limit",
        ):
            if int(getattr(self, name)) < 1:
                raise ValueError(f"{name} must be positive")
        if self.retries < 0 or self.request_timeout_seconds <= 0:
            raise ValueError("retries must be non-negative and timeout positive")
        if self.retrieval_budget < 0:
            raise ValueError("retrieval_budget must be non-negative")
        if self.retrieval_max_results < 1 or self.retrieval_result_limit < 1:
            raise ValueError("retrieval result limits must be positive")
        unknown = set(self.context) - {"failing-tests", "error-traceback"}
        if unknown:
            raise ValueError(f"unknown context enrichment: {sorted(unknown)}")
        self.context = list(dict.fromkeys(self.context))
        return self

    def to_dict(self) -> Dict[str, Any]:
        """Serialize limits only; credentials are intentionally impossible here."""
        return asdict(self)


def _strict_instruction(file: str) -> str:
    return f"""Repair the defect at the suspicious location.
Return exactly one unified diff modifying only {file}.
Use paths `--- a/{file}` and `+++ b/{file}` and include valid @@ hunks.
Do not return prose, shell commands, markdown other than an optional ```diff fence,
new files, renames, test modifications, or edits outside the checkout.
If you cannot improve the patch, return exactly CANNOT_IMPROVE."""


class LLMRepair(RepairAlgorithm):
    """Generate safe unified diffs and validate them with Assignment 3 machinery."""

    name = "llm"

    def __init__(
        self,
        options: Optional[LLMRepairOptions] = None,
        *,
        client: Optional[LLMClient] = None,
        validator_factory: Callable[..., RealPatchValidator] = RealPatchValidator,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        self.options = (options or LLMRepairOptions()).normalized()
        self.client = client
        self.validator_factory = validator_factory
        self.sleeper = sleeper

    def _client(self) -> LLMClient:
        if self.client is None:
            self.client = OpenAIChatClient.from_environment()
        return self.client

    def repair(self, context: RepairContext) -> RepairResult:
        if context.benchmark is None or not context.oracle_patch:
            raise ValueError("real LLM repair requires benchmark and developer patch")
        if not context.fault_locations:
            raise ValueError("LLM repair requires at least one fault location")
        project_dir = Path(context.workdir).resolve()
        artifact_dir = Path(
            context.artifact_dir or project_dir.parent / "llm-repair-artifacts"
        ).resolve()
        patch_dir = artifact_dir / "candidate_diffs"
        patch_dir.mkdir(parents=True, exist_ok=True)
        (artifact_dir / "developer.patch").write_text(
            context.oracle_patch, encoding="utf-8"
        )
        validator = self.validator_factory(
            context.benchmark, context.bug.project, context.bug.bug_id,
            project_dir, project_dir.parent / f".apr_llm_candidates_{time.time_ns()}",
        )
        location = context.fault_locations[0]
        prompt, prompt_meta = self.build_prompt(context, location)
        messages: List[Dict[str, str]] = [
            {"role": "system", "content": (
                "You are a program-repair assistant. Follow the requested output "
                "format exactly and never propose commands or test edits."
            )},
            {"role": "user", "content": prompt},
        ]
        started = time.perf_counter()
        query_records: List[Dict[str, Any]] = []
        conversations: List[Dict[str, Any]] = []
        evaluations: List[PatchEvaluation] = []
        parsing_failures: List[Dict[str, Any]] = []
        retrieval_trace: List[Dict[str, Any]] = []
        retriever = (
            StaticProjectRetriever(
                project_dir, max_results=self.options.retrieval_max_results,
                snippet_limit=self.options.retrieval_result_limit,
            ) if self.options.retrieval_budget else None
        )
        retrieval_stop_reason = (
            "not-requested" if retriever is not None else "disabled"
        )
        first_plausible: Optional[float] = None
        stop_reason = "candidate-budget-exhausted"
        max_turns = (
            min(self.options.max_iterations, self.options.query_budget)
            if self.options.iterative else
            min(self.options.max_patch_candidates, self.options.query_budget)
        )
        iteration = 0
        while iteration < max_turns and len(evaluations) < self.options.candidate_budget:
            iteration += 1
            try:
                reply = self._complete_with_retries(messages, query_records, iteration)
            except LLMClientError as exc:
                stop_reason = "api-error"
                retrieval_stop_reason = "api-error"
                conversations.append({
                    "iteration": iteration, "role": "error",
                    "content": truncate(str(exc), 1000),
                    "recoverable": exc.transient,
                })
                break
            content = reply.content.strip()
            retrieval_stop = None
            while content.lstrip().upper().startswith("RETRIEVE:"):
                if retriever is None:
                    retrieval_stop = "retrieval-disabled"
                    break
                if len(retrieval_trace) >= self.options.retrieval_budget:
                    retrieval_stop = "retrieval-budget-exhausted"
                    break
                try:
                    request = parse_retrieval_request(content)
                    if request is None:
                        raise RetrievalError("invalid retrieval request")
                    result = retriever.execute(request.tool, request.name)
                except RetrievalError as exc:
                    retrieval_trace.append({
                        "step": len(retrieval_trace) + 1,
                        "status": "rejected", "error": str(exc),
                    })
                    retrieval_stop = "invalid-retrieval-request"
                    break
                messages.append({"role": "assistant", "content": content})
                conversations.append({
                    "iteration": iteration, "role": "assistant",
                    "content": content, "retrieval_request": True,
                })
                step = {"step": len(retrieval_trace) + 1, **result}
                retrieval_trace.append(step)
                retrieval_stop_reason = "continuing-after-retrieval"
                tool_message = format_retrieval_result(
                    result, self.options.retrieval_result_limit
                )
                messages.append({"role": "user", "content": tool_message})
                conversations.append({
                    "iteration": iteration, "role": "tool",
                    "tool": request.tool, "argument": request.name,
                    "content": tool_message, "status": result["status"],
                })
                if len(query_records) >= self.options.query_budget:
                    retrieval_stop = "query-budget-exhausted"
                    break
                try:
                    reply = self._complete_with_retries(
                        messages, query_records, iteration
                    )
                except LLMClientError as exc:
                    conversations.append({
                        "iteration": iteration, "role": "error",
                        "content": truncate(str(exc), 1000),
                    })
                    retrieval_stop = "api-error"
                    break
                content = reply.content.strip()
            if retrieval_stop:
                stop_reason = retrieval_stop
                retrieval_stop_reason = retrieval_stop
                break
            if retriever is not None:
                retrieval_stop_reason = (
                    "patch-produced" if retrieval_trace
                    else "patch-produced-without-retrieval"
                )
            messages.append({"role": "assistant", "content": content})
            conversations.append({
                "iteration": iteration, "role": "assistant",
                "content": truncate(content, self.options.code_context_limit),
            })
            if content.upper() == "CANNOT_IMPROVE" or "CANNOT_IMPROVE" in content.upper():
                stop_reason = "model-cannot-improve"
                if retriever is not None:
                    retrieval_stop_reason = "model-stopped"
                break
            try:
                parsed = parse_and_apply(
                    content, project_dir,
                    allowed_files=[item.file for item in context.fault_locations],
                )
            except (PatchParseError, ValueError) as exc:
                failure = {
                    "iteration": iteration, "status": "rejected",
                    "error": str(exc),
                }
                parsing_failures.append(failure)
                if not self.options.iterative:
                    stop_reason = "malformed-response"
                    continue
                feedback = truncate(
                    "Your response was rejected before validation: " + str(exc)
                    + "\nReturn a corrected unified diff using the required format.",
                    self.options.feedback_limit,
                )
                messages.append({"role": "user", "content": feedback})
                conversations.append({
                    "iteration": iteration, "role": "user",
                    "feedback_type": "parsing-error", "content": feedback,
                })
                stop_reason = "iteration-limit"
                continue

            candidate_id = len(evaluations) + 1
            candidate = CandidatePatch(
                candidate_id=candidate_id, template="llm",
                file=parsed.file, line=parsed.line, diff=parsed.diff,
                removed=parsed.removed, added=parsed.added,
            )
            diff_path = patch_dir / f"candidate_{candidate_id:04d}.patch"
            diff_path.write_text(parsed.diff, encoding="utf-8")
            plausible, correct, passed, total, error, validation = validator.validate(
                candidate, parsed.patched_source, context.oracle_patch
            )
            validation.update({
                "diff_artifact": str(diff_path), "iteration": iteration,
                "parsing_status": "accepted",
            })
            evaluation = PatchEvaluation(
                candidate=candidate, plausible=plausible, correct=correct,
                tests_passed=passed, tests_total=total,
                fl_score=location.score, error=error,
                generation_rank=candidate_id, ranked_rank=candidate_id,
                validation=validation,
            )
            evaluations.append(evaluation)
            if plausible:
                first_plausible = time.perf_counter() - started
                stop_reason = "plausible-patch-found"
                break
            if not self.options.iterative:
                stop_reason = "candidate-budget-exhausted"
                messages = messages[:2]
                continue
            feedback, feedback_type = self._validation_feedback(validation, error)
            feedback = truncate(feedback, self.options.feedback_limit)
            messages.append({"role": "user", "content": feedback})
            conversations.append({
                "iteration": iteration, "role": "user",
                "feedback_type": feedback_type, "content": feedback,
            })
            stop_reason = "iteration-limit"

        total = time.perf_counter() - started
        if len(query_records) >= self.options.query_budget and not any(
            item.plausible for item in evaluations
        ):
            stop_reason = "query-budget-exhausted"
        plausible = [item for item in evaluations if item.plausible]
        correct = [item for item in evaluations if item.correct]
        best = correct[0] if correct else (plausible[0] if plausible else None)
        perfect = perfect_locations_from_diff(context.oracle_patch)
        fl_mode = (
            "perfect" if location.technique.startswith("perfect") else "auto"
        )
        details = {
            "project": context.bug.project, "bug_id": context.bug.bug_id,
            "technique": "llm", "execution_mode": "real",
            "fl_mode": fl_mode, "fl_technique": location.technique,
            "localization_provenance": context.localization_provenance,
            "suspicious_lines": [item.to_dict() for item in context.fault_locations],
            "ground_truth_location": perfect[0] if perfect else None,
            "llm": {
                **self.options.to_dict(),
                "base_url": os.environ.get("GPT_RUB_BASE_URL", "").rstrip("/"),
                "query_count": len(query_records), "queries": query_records,
                "conversation": conversations,
                "parsing_failures": parsing_failures,
                "retrieval_budget": self.options.retrieval_budget,
                "retrieval_steps": len(retrieval_trace),
                "retrieval_stop_reason": retrieval_stop_reason,
                "retrieval_trace": retrieval_trace,
            },
            "context_configuration": prompt_meta,
            "candidates_total": len(evaluations),
            "plausible_count": len(plausible), "correct_count": len(correct),
            "time_to_first_plausible": (
                round(first_plausible, 6) if first_plausible is not None else None
            ),
            "total_time_seconds": round(total, 6),
            "iteration_count": iteration, "stop_reason": stop_reason,
            "patches": [item.to_dict() for item in evaluations],
            "developer_patch_source": "git-diff:buggy-HEAD-to-fixed-commit",
        }
        return RepairResult(
            strategy="llm", applied=bool(plausible),
            is_correct_fix=bool(correct), patch=best.candidate.diff if best else None,
            summary=(
                f"{len(query_records)} LLM queries, {len(evaluations)} candidates, "
                f"{len(plausible)} plausible, {len(correct)} correct; {stop_reason}"
            ), details=details,
        )

    def build_prompt(self, context: RepairContext, location) -> tuple[str, Dict[str, Any]]:
        region, function, start, end = source_region(
            context.workdir, location.file, location.line,
            limit=self.options.code_context_limit,
        )
        sections = [
            "# Repair target",
            f"Project: {context.bug.project}", f"Bug: {context.bug.bug_id}",
            f"Source file: {location.file}",
            f"Suspicious line: {location.line}",
            f"Suspicious rank: 1", f"Suspicious score: {location.score:.6f}",
            f"Enclosing symbol: {function or 'unknown'}",
            f"Code region lines: {start}-{end}",
            "\n# Buggy source region\n```python\n" + region + "\n```",
        ]
        meta: Dict[str, Any] = {
            "enabled": list(self.options.context),
            "code_context_limit": self.options.code_context_limit,
            "test_context_limit": self.options.test_context_limit,
            "error_context_limit": self.options.error_context_limit,
            "source_file": location.file, "source_start": start,
            "source_end": end, "function": function,
        }
        if "failing-tests" in self.options.context:
            tests = failing_test_bodies(
                context.workdir, context.bug.test_file,
                limit=self.options.test_context_limit,
            )
            sections.append("\n# Relevant failing-test source\n```python\n" + tests + "\n```")
            meta["failing_tests_included"] = bool(tests)
        else:
            meta["failing_tests_included"] = False
        if "error-traceback" in self.options.context:
            raw = context.test_result.raw_output if context.test_result else ""
            error = truncate(raw, self.options.error_context_limit)
            sections.append("\n# Real failing-test output and traceback\n```text\n" + error + "\n```")
            meta["error_traceback_included"] = bool(error)
        else:
            meta["error_traceback_included"] = False
        sections.append("\n# Required response\n" + _strict_instruction(location.file))
        if self.options.retrieval_budget:
            sections.append(
                "\n# Optional bounded context retrieval\n"
                "Before the patch you may return exactly one command per turn:\n"
                "RETRIEVE: get_function_definition(\"name\")\n"
                "RETRIEVE: get_class_definition(\"name\")\n"
                "RETRIEVE: find_usages(\"name\")\n"
                "Only these tools and one identifier argument are allowed. After a tool "
                "result, continue with another retrieval or the required patch."
            )
            meta["retrieval_budget"] = self.options.retrieval_budget
        return "\n".join(sections), meta

    def _complete_with_retries(
        self, messages: Sequence[Dict[str, str]], records: List[Dict[str, Any]],
        iteration: int,
    ) -> LLMReply:
        attempt = 0
        while True:
            started = time.perf_counter()
            try:
                reply = self._client().complete(
                    messages, model=self.options.model,
                    temperature=self.options.temperature,
                    max_tokens=self.options.max_output_tokens,
                    timeout_seconds=self.options.request_timeout_seconds,
                )
                if not reply.content.strip():
                    raise LLMClientError("LLM returned an empty response")
                records.append({
                    "query_number": len(records) + 1, "iteration": iteration,
                    "attempt": attempt + 1, "model": reply.model or self.options.model,
                    "temperature": self.options.temperature,
                    "request_duration_seconds": round(
                        reply.duration_seconds or time.perf_counter() - started, 6
                    ),
                    "prompt_tokens": reply.prompt_tokens,
                    "completion_tokens": reply.completion_tokens,
                    "total_tokens": reply.total_tokens,
                    "finish_reason": reply.finish_reason,
                    "response_empty": False,
                    "request_options": reply.metadata,
                })
                return reply
            except LLMClientError as exc:
                records.append({
                    "query_number": len(records) + 1, "iteration": iteration,
                    "attempt": attempt + 1, "model": self.options.model,
                    "temperature": self.options.temperature,
                    "request_duration_seconds": round(time.perf_counter() - started, 6),
                    "status": "error", "error": truncate(str(exc), 500),
                    "transient": exc.transient,
                })
                if (
                    not exc.transient or attempt >= self.options.retries
                    or len(records) >= self.options.query_budget
                ):
                    raise
                self.sleeper(self.options.retry_backoff_seconds * (2 ** attempt))
                attempt += 1

    def _validation_feedback(
        self, validation: Dict[str, Any], error: str
    ) -> tuple[str, str]:
        if validation.get("compile", {}).get("returncode") not in (None, 0):
            item = validation["compile"]
            detail = item.get("stderr") or item.get("stdout") or error
            return (
                "The patch did not compile. Relevant compiler output:\n" + detail
                + "\nRevise the same source file and return a complete unified diff.",
                "compile-error",
            )
        tests = validation.get("failing_tests") or validation.get("regression_tests")
        if tests:
            detail = tests.get("raw_output") or tests.get("stderr") or error
            return (
                "The real test validation failed. Relevant bounded output:\n" + detail
                + "\nRevise your patch to address this failure; return one unified diff.",
                "test-failure",
            )
        return (
            "Patch validation failed: " + (error or "unknown validation failure")
            + "\nReturn a corrected unified diff.",
            "validation-error",
        )
