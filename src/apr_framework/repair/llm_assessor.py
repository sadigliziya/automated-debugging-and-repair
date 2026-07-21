"""LLM semantic assessment and deterministic plausible-patch reranking."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..interfaces.repair import RepairContext
from ..llm.client import LLMClient, LLMClientError, OpenAIChatClient
from ..llm.context import failing_test_bodies, source_region, truncate


_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


@dataclass
class AssessmentOptions:
    model: str = ""
    temperature: float = 0.0
    request_timeout_seconds: float = 60.0
    max_output_tokens: int = 400
    query_budget: int = 10
    context_limit: int = 9000

    def normalized(self) -> "AssessmentOptions":
        self.model = self.model or os.environ.get("GPT_RUB_MODEL", "")
        if not self.model:
            raise LLMClientError("pass --model or set GPT_RUB_MODEL for assessment")
        if self.query_budget < 1 or self.context_limit < 1 or self.max_output_tokens < 1:
            raise ValueError("assessment limits must be positive")
        return self

    def to_dict(self):
        return asdict(self)


class LLMPatchAssessor:
    """Score every plausible patch; failures safely receive no favorable score."""

    def __init__(self, options=None, *, client: Optional[LLMClient] = None) -> None:
        self.options = (options or AssessmentOptions()).normalized()
        self.client = client

    def _client(self):
        if self.client is None:
            self.client = OpenAIChatClient.from_environment()
        return self.client

    def assess_report(
        self, context: RepairContext, report: Dict[str, Any]
    ) -> Dict[str, Any]:
        plausible = [item for item in report.get("patches", []) if item.get("plausible")]
        records: List[Dict[str, Any]] = []
        started = time.perf_counter()
        for index, patch in enumerate(plausible):
            before = patch.get("ranked_rank") or patch.get("generation_rank") or index + 1
            patch["rank_before_assessment"] = before
            if index >= self.options.query_budget:
                assessment = {
                    "status": "budget-exhausted", "score": 0.0,
                    "rationale": "not assessed because the query budget was exhausted",
                    "favorable_default": False,
                }
            else:
                assessment = self._assess_one(context, patch, index + 1)
            patch["assessment"] = assessment
            records.append({
                "candidate_id": patch["candidate"]["candidate_id"], **assessment,
            })
        plausible.sort(key=lambda item: (
            -float(item["assessment"]["score"]),
            int(item["rank_before_assessment"]),
            int(item["candidate"]["candidate_id"]),
        ))
        for rank, patch in enumerate(plausible, 1):
            patch["rank_after_assessment"] = rank
            patch["ranked_rank"] = rank
        before_correct = min((
            item["rank_before_assessment"] for item in plausible if item.get("correct")
        ), default=None)
        after_correct = min((
            item["rank_after_assessment"] for item in plausible if item.get("correct")
        ), default=None)
        report["assessment"] = {
            "execution_mode": "real", "method": "llm-semantic-quality",
            "model": self.options.model, "temperature": self.options.temperature,
            "query_count": min(len(plausible), self.options.query_budget),
            "plausible_patches": len(plausible), "records": records,
            "correct_patch_rank_before": before_correct,
            "correct_patch_rank_after": after_correct,
            "total_time_seconds": round(time.perf_counter() - started, 6),
            "score_meaning": "0=unsupported/incorrect, 1=strong semantic fix",
            "stores_chain_of_thought": False,
        }
        return report

    def _assess_one(self, context, patch, query_number):
        candidate = patch["candidate"]
        try:
            code, symbol, start, end = source_region(
                context.workdir, candidate["file"], int(candidate["line"]),
                limit=self.options.context_limit // 2,
            )
            tests = failing_test_bodies(
                context.workdir, context.bug.test_file,
                limit=self.options.context_limit // 3,
            )
            prompt = f"""Assess semantic correctness without hidden chain-of-thought.
Project: {context.bug.project}#{context.bug.bug_id}
Source: {candidate['file']} lines {start}-{end}, symbol {symbol or 'unknown'}

# Original buggy code
```python
{code}
```

# Candidate unified diff
```diff
{candidate['diff']}
```

# Real formerly failing tests which this plausible patch now passes
```python
{tests}
```

Decide whether the patch fixes the underlying bug rather than overfitting.
Return only {{"score":0.0,"rationale":"one concise explanation"}}.
Score must be between 0 and 1. Do not include chain-of-thought."""
            reply = self._client().complete(
                [
                    {"role": "system", "content": "You are a concise semantic patch assessor."},
                    {"role": "user", "content": prompt},
                ], model=self.options.model, temperature=self.options.temperature,
                max_tokens=self.options.max_output_tokens,
                timeout_seconds=self.options.request_timeout_seconds,
            )
            score, rationale = self.parse_assessment(reply.content)
            return {
                "status": "success", "score": score, "rationale": rationale,
                "query_number": query_number,
                "request_duration_seconds": reply.duration_seconds,
                "finish_reason": reply.finish_reason,
                "request_options": reply.metadata,
                "token_usage": {
                    "prompt": reply.prompt_tokens, "completion": reply.completion_tokens,
                    "total": reply.total_tokens,
                },
            }
        except (LLMClientError, ValueError) as exc:
            return {
                "status": "error", "score": 0.0,
                "rationale": truncate(str(exc), 500),
                "query_number": query_number, "favorable_default": False,
            }

    @staticmethod
    def parse_assessment(content: str):
        text = content.strip()
        match = _FENCE.fullmatch(text)
        if match:
            text = match.group(1).strip()
        try:
            data = json.loads(text)
            score = float(data["score"])
            rationale = str(data["rationale"]).strip()
        except (TypeError, ValueError, KeyError, json.JSONDecodeError) as exc:
            raise ValueError("malformed assessment response") from exc
        if not 0.0 <= score <= 1.0:
            raise ValueError("assessment score is outside [0,1]")
        if not rationale:
            raise ValueError("assessment rationale is empty")
        return score, truncate(rationale, 1000)
