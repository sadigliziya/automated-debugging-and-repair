"""Bounded, deterministic source and test context extraction."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Iterable, Optional, Tuple


def truncate(text: str, limit: int, marker: str = "\n... [truncated] ...\n") -> str:
    """Deterministically retain the beginning and end of bounded text."""
    if limit < 1:
        return ""
    if len(text) <= limit:
        return text
    room = max(0, limit - len(marker))
    head = (room * 2) // 3
    return text[:head] + marker + text[-(room - head):]


def safe_project_file(project_dir: Path, relative: str) -> Path:
    """Resolve one project-relative path without allowing checkout escape."""
    root = Path(project_dir).resolve()
    raw = Path(relative)
    if raw.is_absolute() or ".." in raw.parts:
        raise ValueError(f"unsafe project path: {relative!r}")
    path = (root / raw).resolve()
    if root not in path.parents or not path.is_file():
        raise ValueError(f"project file does not exist: {relative!r}")
    return path


def source_region(
    project_dir: Path, relative: str, line: int, limit: int = 8000,
    radius: int = 30,
) -> Tuple[str, Optional[str], int, int]:
    """Return the smallest enclosing function/class or a bounded line window."""
    path = safe_project_file(project_dir, relative)
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not 1 <= line <= len(lines):
        raise ValueError(f"invalid line {line} for {relative}")
    start, end, name = max(1, line - radius), min(len(lines), line + radius), None
    try:
        tree = ast.parse(text)
        containers = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                node_end = getattr(node, "end_lineno", node.lineno)
                if node.lineno <= line <= node_end:
                    containers.append((node_end - node.lineno, node))
        if containers:
            node = min(containers, key=lambda item: item[0])[1]
            start, end = node.lineno, getattr(node, "end_lineno", node.lineno)
            name = node.name
    except SyntaxError:
        pass
    numbered = "\n".join(
        f"{number:5}: {lines[number - 1]}" for number in range(start, end + 1)
    )
    return truncate(numbered, limit), name, start, end


def failing_test_bodies(
    project_dir: Path, test_file: Optional[str], limit: int = 6000,
) -> str:
    """Return bounded real test source from BugsInPy metadata."""
    if not test_file:
        return ""
    chunks = []
    for relative in str(test_file).split(";"):
        relative = relative.strip()
        if not relative:
            continue
        try:
            path = safe_project_file(project_dir, relative)
        except ValueError:
            continue
        chunks.append(f"### {Path(relative).as_posix()}\n{path.read_text(encoding='utf-8')}")
    return truncate("\n\n".join(chunks), limit)
