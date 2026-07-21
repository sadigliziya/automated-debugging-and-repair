"""Strict extraction, validation, and application of model-produced diffs."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from ..llm.context import safe_project_file


class PatchParseError(ValueError):
    """The model response is not one safe, applicable unified diff."""


@dataclass
class ParsedPatch:
    diff: str
    file: str
    patched_source: str
    removed: List[str]
    added: List[str]
    line: int


_FENCE = re.compile(r"```(?:diff|patch)?\s*\n(?P<body>.*?)```", re.DOTALL | re.IGNORECASE)
_HUNK = re.compile(
    r"^@@ -(?P<old>\d+)(?:,(?P<old_count>\d+))? "
    r"\+(?P<new>\d+)(?:,(?P<new_count>\d+))? @@"
)


def extract_diff(response: str) -> str:
    """Extract exactly one fenced or bare unified diff from an LLM response."""
    if not response or not response.strip():
        raise PatchParseError("empty LLM response")
    matches = list(_FENCE.finditer(response))
    if len(matches) > 1:
        raise PatchParseError("response contains multiple fenced blocks")
    text = matches[0].group("body") if matches else response
    start = text.find("--- ")
    if start < 0:
        raise PatchParseError("response does not contain a unified diff")
    text = text[start:].strip() + "\n"
    if "@@ " not in text:
        raise PatchParseError("unified diff contains no hunk")
    return text


def _header_path(raw: str, prefix: str) -> str:
    value = raw[len(prefix):].strip().split("\t", 1)[0]
    if value.startswith(("a/", "b/")):
        value = value[2:]
    path = Path(value)
    if not value or value == "/dev/null" or path.is_absolute() or ".." in path.parts:
        raise PatchParseError(f"unsafe diff path: {value!r}")
    return path.as_posix()


def parse_and_apply(
    response: str,
    project_dir: Path,
    *,
    allowed_files: Optional[Sequence[str]] = None,
) -> ParsedPatch:
    """Validate and apply one single-file unified diff in memory."""
    diff = extract_diff(response)
    lines = diff.splitlines()
    old_headers = [line for line in lines if line.startswith("--- ")]
    new_headers = [line for line in lines if line.startswith("+++ ")]
    if len(old_headers) != 1 or len(new_headers) != 1:
        raise PatchParseError("exactly one modified file is required")
    old_path = _header_path(old_headers[0], "--- ")
    new_path = _header_path(new_headers[0], "+++ ")
    if old_path != new_path:
        raise PatchParseError("renames and file creation are not allowed")
    allowed = {Path(item).as_posix() for item in (allowed_files or [])}
    if allowed and old_path not in allowed:
        raise PatchParseError(f"diff target {old_path!r} is not an allowed suspicious file")
    source_path = safe_project_file(project_dir, old_path)
    original_text = source_path.read_text(encoding="utf-8")
    original = original_text.splitlines()
    output: List[str] = []
    removed: List[str] = []
    added: List[str] = []
    cursor = 0
    first_line = 1
    index = 0
    while index < len(lines):
        match = _HUNK.match(lines[index])
        if not match:
            index += 1
            continue
        old_start = int(match.group("old"))
        expected_old = int(match.group("old_count") or "1")
        expected_new = int(match.group("new_count") or "1")
        if old_start - 1 < cursor or old_start - 1 > len(original):
            raise PatchParseError("overlapping or out-of-range diff hunk")
        output.extend(original[cursor:old_start - 1])
        cursor = old_start - 1
        first_line = old_start
        used_old = used_new = 0
        index += 1
        while index < len(lines) and not _HUNK.match(lines[index]):
            raw = lines[index]
            if raw.startswith(("--- ", "+++ ", "diff --git ")):
                break
            if raw == "\\ No newline at end of file":
                index += 1
                continue
            if not raw or raw[0] not in " +-":
                raise PatchParseError(f"invalid hunk line: {raw!r}")
            marker, content = raw[0], raw[1:]
            if marker in " -":
                if cursor >= len(original) or original[cursor] != content:
                    raise PatchParseError("diff context does not match checked-out source")
                cursor += 1
                used_old += 1
            if marker in " +":
                output.append(content)
                used_new += 1
            if marker == "-":
                removed.append(content.strip())
            elif marker == "+":
                added.append(content.strip())
            index += 1
        if used_old != expected_old or used_new != expected_new:
            raise PatchParseError("diff hunk line counts are inconsistent")
    if not removed and not added:
        raise PatchParseError("diff contains no source edit")
    output.extend(original[cursor:])
    trailing = "\n" if original_text.endswith("\n") else ""
    return ParsedPatch(
        diff=diff, file=old_path, patched_source="\n".join(output) + trailing,
        removed=removed, added=added, line=first_line,
    )
