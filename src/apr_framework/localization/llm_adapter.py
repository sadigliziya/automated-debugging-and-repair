"""Assignment 5 LLM fault localization over real BugsInPy evidence."""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..benchmarks.bugsinpy.adapter import BugsInPyBenchmark
from ..interfaces.fault_localization import FaultLocation
from ..llm.client import LLMClient, LLMClientError, OpenAIChatClient
from ..llm.context import failing_test_bodies, safe_project_file, source_region, truncate
from ..models import ExecutionMode, Status
from .base import LocalizationBackend, LocalizationError
from .models import FaultLocalizationResult, LocalizationMode, LocalizationRequest


_JSON_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_TRACE_PATH = re.compile(r"(?P<path>[A-Za-z0-9_./\\-]+\.py)(?::|\", line )(?P<line>\d+)")


class LLMFaultLocalizer(LocalizationBackend):
    """Use one bounded GPT@RUB request to rank real checked-out source lines."""

    name = "llm"

    def __init__(self, client: Optional[LLMClient] = None, logger=None) -> None:
        self.client = client
        self.logger = logger

    def is_available(self) -> bool:
        return self.client is not None or all(os.environ.get(name) for name in (
            "GPT_RUB_API_KEY", "GPT_RUB_BASE_URL", "GPT_RUB_MODEL"
        ))

    def _client(self) -> LLMClient:
        if self.client is None:
            self.client = OpenAIChatClient.from_environment()
        return self.client

    def localize(self, request: LocalizationRequest) -> FaultLocalizationResult:
        if request.simulated:
            raise LocalizationError("LLM fault localization has no simulated mode")
        if request.llm_query_budget < 1:
            raise LocalizationError("LLM fault localization query budget must be positive")
        model = request.model or os.environ.get("GPT_RUB_MODEL", "")
        if not model:
            raise LocalizationError("pass --model or set GPT_RUB_MODEL")
        benchmark = BugsInPyBenchmark(
            home=request.bugsinpy_home, timeout_seconds=request.timeout_seconds
        )
        if benchmark.mode is not ExecutionMode.REAL:
            raise LocalizationError("LLM localization requires a real BugsInPy checkout")
        workspace = Path(request.workdir).resolve() / (
            f"{request.project}_{request.bug_id}_llmfl_{uuid.uuid4().hex[:12]}"
        )
        started = time.perf_counter()
        checkout = benchmark.checkout(request.project, request.bug_id, workspace)
        if not checkout.success:
            raise LocalizationError(f"BugsInPy checkout failed: {checkout.message}")
        benchmark.prepare(request.project, request.bug_id, workspace)
        project_dir = Path(checkout.workdir).resolve()
        baseline = benchmark.run_tests_in_project(
            request.project, request.bug_id, project_dir, all_tests=False
        )
        if not baseline.valid or baseline.failed < 1:
            raise LocalizationError(
                "LLM localization requires a valid red baseline: " + baseline.summary()
            )
        bug = benchmark.get_bug(request.project, request.bug_id)
        sources = self._source_evidence(
            project_dir, baseline.raw_output, request.llm_context_limit
        )
        tests = failing_test_bodies(
            project_dir, bug.test_file, limit=max(1000, request.llm_context_limit // 3)
        )
        prompt = self._prompt(
            request, sources, tests,
            truncate(baseline.raw_output, max(1000, request.llm_context_limit // 3)),
        )
        try:
            reply = self._client().complete(
                [
                    {"role": "system", "content": (
                        "You localize software faults from real source and failing tests. "
                        "Return only the requested JSON; do not propose a patch."
                    )},
                    {"role": "user", "content": prompt},
                ],
                model=model, temperature=request.temperature,
                max_tokens=request.llm_max_output_tokens,
                timeout_seconds=request.timeout_seconds,
            )
        except LLMClientError as exc:
            raise LocalizationError(f"LLM localization request failed: {exc}") from exc
        locations = self.parse_locations(reply.content, project_dir)
        if request.top_n is not None:
            locations = locations[:request.top_n]
        duration = time.perf_counter() - started
        return FaultLocalizationResult(
            project=request.project, bug_id=request.bug_id, backend=self.name,
            mode=LocalizationMode.LLM, metric="llm-ranked",
            execution_mode=ExecutionMode.REAL, status=Status.SUCCESS,
            ranked_locations=locations, execution_time_seconds=duration,
            metadata={
                "workspace": str(workspace), "project_dir": str(project_dir),
                "provenance": {
                    "kind": "real-gpt-rub-fault-localization",
                    "used_developer_ground_truth": False,
                    "source_files": [item["file"] for item in sources],
                    "failing_tests": list(baseline.failing_tests),
                },
                "model": reply.model or model,
                "temperature": request.temperature, "query_count": 1,
                "request_duration_seconds": reply.duration_seconds,
                "finish_reason": reply.finish_reason,
                "request_options": reply.metadata,
                "token_usage": {
                    "prompt": reply.prompt_tokens,
                    "completion": reply.completion_tokens,
                    "total": reply.total_tokens,
                },
                "prompt_configuration": {
                    "context_limit": request.llm_context_limit,
                    "max_output_tokens": request.llm_max_output_tokens,
                    "source_files": len(sources),
                    "failing_test_source_included": bool(tests),
                    "error_output_included": True,
                },
                "baseline_test": baseline.to_dict(),
            },
        )

    def _source_evidence(self, root: Path, output: str, limit: int):
        candidates: List[Tuple[str, int]] = []
        seen = set()
        for match in _TRACE_PATH.finditer(output):
            raw = match.group("path").replace("\\", "/")
            if "/tests/" in f"/{raw}" or Path(raw).name.startswith("test_"):
                continue
            path = Path(raw)
            if path.is_absolute():
                try:
                    relative = path.resolve().relative_to(root).as_posix()
                except ValueError:
                    continue
            else:
                parts = path.parts
                relative = None
                for index in range(len(parts)):
                    trial = Path(*parts[index:]).as_posix()
                    try:
                        safe_project_file(root, trial)
                        relative = trial
                        break
                    except ValueError:
                        continue
                if relative is None:
                    continue
            key = (relative, int(match.group("line")))
            if key not in seen:
                seen.add(key); candidates.append(key)
        if not candidates:
            for path in sorted(root.rglob("*.py"), key=lambda item: item.as_posix()):
                rel = path.relative_to(root).as_posix()
                if "tests" not in Path(rel).parts and "env" not in Path(rel).parts:
                    candidates.append((rel, 1))
                    break
        evidence = []
        per_file = max(1000, limit // max(1, min(5, len(candidates))))
        for relative, line in candidates[:5]:
            try:
                region, symbol, start, end = source_region(
                    root, relative, line, limit=per_file, radius=60
                )
            except ValueError:
                continue
            evidence.append({
                "file": relative, "trace_line": line, "symbol": symbol,
                "start": start, "end": end, "source": region,
            })
        if not evidence:
            raise LocalizationError("no real source evidence could be resolved")
        return evidence

    @staticmethod
    def _prompt(request, sources, tests, errors):
        source_text = "\n\n".join(
            f"## {item['file']} lines {item['start']}-{item['end']}\n```python\n{item['source']}\n```"
            for item in sources
        )
        return f"""Project: {request.project}
Bug: {request.bug_id}

# Relevant real source
{source_text}

# Real failing-test bodies
```python
{tests}
```

# Real error output, assertions, and traceback
```text
{errors}
```

Identify and rank the production lines most likely responsible. Never use or
infer a developer patch. Return only JSON in this exact schema:
{{"locations":[{{"file":"relative/path.py","line":12,"score":0.9,"reason":"concise rationale"}}]}}
Scores must be numbers from 0 to 1. Rank most suspicious first. Do not return
test files, absolute paths, duplicate locations, markdown, or prose outside JSON."""

    @staticmethod
    def parse_locations(content: str, project_dir: Path) -> List[FaultLocation]:
        text = content.strip()
        match = _JSON_FENCE.fullmatch(text)
        if match:
            text = match.group(1).strip()
        try:
            data = json.loads(text)
        except (TypeError, json.JSONDecodeError) as exc:
            raise LocalizationError("LLM-FL response is not valid JSON") from exc
        rows = data.get("locations") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise LocalizationError("LLM-FL response lacks a locations list")
        result: List[FaultLocation] = []
        seen = set()
        for rank, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                continue
            try:
                relative = Path(str(row["file"])).as_posix()
                line = int(row["line"])
                score = float(row["score"])
                path = safe_project_file(project_dir, relative)
            except (KeyError, TypeError, ValueError):
                continue
            if not 0.0 <= score <= 1.0:
                continue
            line_count = len(path.read_text(encoding="utf-8").splitlines())
            key = (relative, line)
            if key in seen or not 1 <= line <= line_count:
                continue
            if "tests" in Path(relative).parts or Path(relative).name.startswith("test_"):
                continue
            seen.add(key)
            result.append(FaultLocation(
                file=relative, line=line, score=score, technique="llm-fl",
                metadata={"rank": rank, "reason": truncate(str(row.get("reason", "")), 500)},
            ))
        if not result:
            raise LocalizationError("LLM-FL produced no usable source locations")
        return result
