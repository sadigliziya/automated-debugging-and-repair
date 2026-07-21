"""Safe static-analysis retrieval tools and protocol for Assignment 5."""

from __future__ import annotations

import ast
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..llm.context import truncate


_IDENTIFIER = re.compile(r"^[A-Za-z_]\w*$")
_REQUEST = re.compile(
    r'^\s*RETRIEVE:\s*(?P<tool>get_function_definition|get_class_definition|find_usages)'
    r'\(\s*["\'](?P<name>[A-Za-z_]\w*)["\']\s*\)\s*$', re.IGNORECASE,
)


class RetrievalError(ValueError):
    """Invalid or unsupported retrieval request."""


@dataclass(frozen=True)
class RetrievalRequest:
    tool: str
    name: str


def parse_retrieval_request(text: str) -> Optional[RetrievalRequest]:
    """Parse one exact allow-listed retrieval command, or return ``None``."""
    if not text.lstrip().upper().startswith("RETRIEVE:"):
        return None
    match = _REQUEST.fullmatch(text)
    if not match:
        raise RetrievalError("malformed or unsupported retrieval request")
    return RetrievalRequest(match.group("tool").lower(), match.group("name"))


class StaticProjectRetriever:
    """AST/text retrieval restricted to Python files under one checkout."""

    def __init__(
        self, project_dir: Path, *, max_results: int = 5,
        snippet_limit: int = 4000,
    ) -> None:
        self.root = Path(project_dir).resolve()
        if not self.root.is_dir():
            raise RetrievalError(f"project checkout does not exist: {self.root}")
        if max_results < 1 or snippet_limit < 1:
            raise RetrievalError("retrieval limits must be positive")
        self.max_results = max_results
        self.snippet_limit = snippet_limit

    def execute(self, tool: str, name: str) -> Dict[str, Any]:
        started = time.perf_counter()
        if tool not in {
            "get_function_definition", "get_class_definition", "find_usages"
        }:
            raise RetrievalError(f"unsupported retrieval tool: {tool!r}")
        if not _IDENTIFIER.fullmatch(name):
            raise RetrievalError("retrieval argument must be one Python identifier")
        if tool == "get_function_definition":
            items, syntax_errors = self._definitions(name, functions=True)
        elif tool == "get_class_definition":
            items, syntax_errors = self._definitions(name, functions=False)
        else:
            items, syntax_errors = self._usages(name)
        truncated_count = max(0, len(items) - self.max_results)
        kept = items[: self.max_results]
        status = "found" if kept else "not-found"
        return {
            "tool": tool, "argument": name, "status": status,
            "items": kept, "result_count": len(kept),
            "ambiguous": len(items) > 1,
            "truncated": truncated_count > 0,
            "omitted_results": truncated_count,
            "syntax_errors": syntax_errors,
            "duration_seconds": round(time.perf_counter() - started, 6),
        }

    def _python_files(self) -> Iterable[Path]:
        ignored = {".git", "env", ".venv", "venv", "site-packages", "__pycache__"}
        for path in sorted(self.root.rglob("*.py"), key=lambda item: item.as_posix()):
            if any(part in ignored for part in path.relative_to(self.root).parts):
                continue
            if self.root not in path.resolve().parents:
                continue
            yield path

    def _definitions(self, name: str, *, functions: bool):
        results: List[Dict[str, Any]] = []
        syntax_errors: List[str] = []
        wanted = (ast.FunctionDef, ast.AsyncFunctionDef) if functions else (ast.ClassDef,)
        for path in self._python_files():
            try:
                text = path.read_text(encoding="utf-8")
                tree = ast.parse(text)
            except (UnicodeDecodeError, SyntaxError) as exc:
                syntax_errors.append(path.relative_to(self.root).as_posix())
                continue
            lines = text.splitlines()
            for node in ast.walk(tree):
                if isinstance(node, wanted) and node.name == name:
                    end = getattr(node, "end_lineno", node.lineno)
                    source = "\n".join(lines[node.lineno - 1:end])
                    results.append({
                        "file": path.relative_to(self.root).as_posix(),
                        "line": node.lineno, "end_line": end,
                        "kind": (
                            "class" if isinstance(node, ast.ClassDef)
                            else "async-function" if isinstance(node, ast.AsyncFunctionDef)
                            else "function"
                        ),
                        "source": truncate(source, self.snippet_limit),
                        "truncated": len(source) > self.snippet_limit,
                    })
        results.sort(key=lambda item: (item["file"], item["line"], item["kind"]))
        return results, syntax_errors

    def _usages(self, name: str):
        results: List[Dict[str, Any]] = []
        syntax_errors: List[str] = []
        for path in self._python_files():
            try:
                text = path.read_text(encoding="utf-8")
                tree = ast.parse(text)
            except (UnicodeDecodeError, SyntaxError):
                syntax_errors.append(path.relative_to(self.root).as_posix())
                continue
            lines = text.splitlines()
            seen = set()
            for node in ast.walk(tree):
                matches = (
                    isinstance(node, ast.Name) and node.id == name
                ) or (
                    isinstance(node, ast.Attribute) and node.attr == name
                )
                if not matches or not hasattr(node, "lineno"):
                    continue
                key = node.lineno
                if key in seen:
                    continue
                seen.add(key)
                snippet = lines[node.lineno - 1].strip() if node.lineno <= len(lines) else ""
                results.append({
                    "file": path.relative_to(self.root).as_posix(),
                    "line": node.lineno,
                    "snippet": truncate(snippet, min(self.snippet_limit, 500)),
                })
        results.sort(key=lambda item: (item["file"], item["line"], item["snippet"]))
        return results, syntax_errors


def format_retrieval_result(result: Dict[str, Any], limit: int = 6000) -> str:
    """Render safe retrieval output for the next conversation turn."""
    import json

    return truncate(
        "RETRIEVAL_RESULT\n" + json.dumps(result, indent=2, sort_keys=True), limit
    )
