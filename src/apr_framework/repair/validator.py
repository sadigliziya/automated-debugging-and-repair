"""Developer-diff helpers used to evaluate real fault localization.

Assignment 2 obtains ground-truth locations from the BugsInPy developer commit.
Patch validation and repair correctness are intentionally added later.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Tuple


_HUNK = re.compile(
    r"^@@ -(?P<old>\d+)(?:,(?P<old_count>\d+))? "
    r"\+(?P<new>\d+)(?:,(?P<new_count>\d+))? @@"
)


def normalized_edits(diff_text: str) -> List[Tuple[str, str, int, int, str]]:
    """Return location-sensitive normalized additions/removals from a diff."""
    path = ""
    old_line = new_line = 0
    in_hunk = False
    edits: List[Tuple[str, str, int, int, str]] = []
    for raw in diff_text.splitlines():
        if raw.startswith("diff --git "):
            in_hunk = False
            continue
        if raw.startswith("+++ b/"):
            path = raw[6:]
            continue
        hunk = _HUNK.match(raw)
        if hunk:
            old_line = int(hunk.group("old"))
            new_line = int(hunk.group("new"))
            in_hunk = True
            continue
        if not in_hunk or raw.startswith(("---", "+++", "\\")):
            continue
        marker, content = raw[:1], raw[1:]
        normalized = " ".join(content.strip().split())
        if marker == "-":
            edits.append((path, "remove", old_line, new_line, normalized))
            old_line += 1
        elif marker == "+":
            edits.append((path, "add", old_line, new_line, normalized))
            new_line += 1
        else:
            old_line += 1
            new_line += 1
    return edits


def developer_patch(
    project_dir: Path, fixed_commit: str, timeout_seconds: float = 60.0
) -> str:
    """Obtain the real developer diff against the checked-out buggy HEAD."""
    command = [
        "git", "-C", str(Path(project_dir).resolve()), "diff", "--no-ext-diff",
        "--unified=0", "HEAD", fixed_commit, "--", "*.py",
    ]
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, check=False,
            timeout=timeout_seconds,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"cannot obtain BugsInPy developer patch: {exc}") from exc
    if completed.returncode != 0:
        raise RuntimeError(
            f"developer patch command failed ({completed.returncode}): "
            f"{completed.stderr.strip()}"
        )
    if not normalized_edits(completed.stdout):
        raise RuntimeError(
            f"developer patch {fixed_commit} contains no Python source edits"
        )
    return completed.stdout


def perfect_locations_from_diff(diff_text: str) -> List[Dict[str, Any]]:
    """Map developer source edits to 1-based locations in the buggy checkout."""
    locations: List[Dict[str, Any]] = []
    seen = set()
    for path, kind, old_line, new_line, _content in normalized_edits(diff_text):
        normalized_path = Path(path).as_posix()
        parts = Path(normalized_path).parts
        if (
            not normalized_path.endswith(".py")
            or "tests" in parts
            or Path(normalized_path).name.startswith("test_")
        ):
            continue
        line = max(1, old_line)
        key = (normalized_path, line)
        if key in seen:
            continue
        seen.add(key)
        locations.append({
            "file": normalized_path,
            "line": line,
            "kind": kind,
            "developer_new_line": new_line,
            "source": "git-diff:buggy-HEAD-to-fixed-commit",
        })
    if not locations:
        raise RuntimeError("developer patch has no repairable production locations")
    return locations
