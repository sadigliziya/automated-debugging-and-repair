"""Patch validation for template-based repair (Assignment 3).

Given a candidate's patched source, we *actually run* the bug's reproduction
tests in-process and classify the patch:

* **plausible** -- every test passes (the previously failing tests now pass and
  nothing regresses);
* **correct** -- plausible AND the patch's unified diff matches the BugsInPy
  ground-truth diff (buggy_code -> fixed_code).

Real candidates are handled by ``RealPatchValidator`` in disposable Git
worktrees; this module also supplies the normalized developer-diff comparison
and perfect-location extraction used by that path.
"""

from __future__ import annotations

import difflib
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Tuple


def make_diff(original: List[str], patched: List[str], path: str) -> str:
    """Return a unified diff between two lists of source lines."""
    diff = difflib.unified_diff(
        [l + "\n" for l in original],
        [l + "\n" for l in patched],
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
        lineterm="\n",
    )
    return "".join(diff)


def ground_truth_diff(scenario: Dict[str, Any], path: str) -> str:
    """Unified diff of the scenario's buggy_code -> fixed_code."""
    buggy = scenario["buggy_code"].splitlines()
    fixed = scenario["fixed_code"].splitlines()
    return make_diff(buggy, fixed, path)


def change_sets(diff_text: str) -> Tuple[List[str], List[str]]:
    """Extract (removed, added) content lines from a unified diff, stripped."""
    removed, added = [], []
    for line in diff_text.splitlines():
        if line.startswith(("+++", "---")):
            continue
        if line.startswith("-"):
            removed.append(line[1:].strip())
        elif line.startswith("+"):
            added.append(line[1:].strip())
    return removed, added


def matches_ground_truth(candidate_diff: str, truth_diff: str) -> bool:
    """Compare every production path, location, and normalized edit.

    BugsInPy copies developer-added regression tests into the buggy checkout
    before repair.  Those test hunks are evidence, not program edits a repair
    candidate should reproduce, so correctness compares the complete set of
    non-test Python edits from the developer commit.
    """
    return _production_edits(candidate_diff) == _production_edits(truth_diff)


def _production_edits(diff_text: str):
    return [
        edit for edit in normalized_edits(diff_text)
        if "tests" not in Path(edit[0]).parts
        and not Path(edit[0]).name.startswith("test_")
    ]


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
        # Removals map directly to the buggy file. Pure additions are anchored
        # at the insertion position in that same buggy file.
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


def run_tests(source: str, scenario: Dict[str, Any]) -> Tuple[int, int]:
    """Execute ``source`` against ``scenario``'s tests; return (passed, total).

    Two test styles are supported:

    * ``checks`` -- a list of assertion snippets run after the candidate source
      (optionally preceded by the scenario's ``setup`` prelude, which supplies
      stubs for the project's external collaborators). This is what the faithful
      BugsInPy reproductions use, because their observable effects are
      side-effects and keyword arguments rather than return values.
    * ``tests`` -- the simpler ``entry(*args) == expected`` form.

    A candidate that fails to compile, whose entry function is missing, or that
    raises simply scores the affected test as failing.
    """
    checks = scenario.get("checks")
    if checks:
        return _run_checks(source, scenario.get("setup", ""), checks)
    return _run_entry_tests(source, scenario.get("entry", ""), scenario.get("tests", []))


def _run_checks(source: str, setup: str, checks: List[str]) -> Tuple[int, int]:
    """Run assertion-style checks against ``source`` in a shared namespace."""
    total = len(checks)
    namespace: Dict[str, Any] = {}
    try:
        if setup:
            exec(compile(setup, "<setup>", "exec"), namespace)  # noqa: S102
        exec(compile(source, "<candidate>", "exec"), namespace)  # noqa: S102
    except Exception:
        return 0, total
    passed = 0
    for check in checks:
        # Each check runs in a copy so one failure cannot corrupt the next.
        scope = dict(namespace)
        try:
            exec(compile(check, "<check>", "exec"), scope)  # noqa: S102
        except Exception:
            continue
        passed += 1
    return passed, total


def _run_entry_tests(
    source: str, entry: str, tests: List[Dict[str, Any]]
) -> Tuple[int, int]:
    """Run ``entry(*args) == expected`` style tests against ``source``."""
    total = len(tests)
    namespace: Dict[str, Any] = {}
    try:
        exec(compile(source, "<candidate>", "exec"), namespace)  # noqa: S102
    except Exception:
        return 0, total
    fn = namespace.get(entry)
    if not callable(fn):
        return 0, total
    passed = 0
    for test in tests:
        try:
            result = fn(*test.get("args", []))
        except Exception:
            continue
        if result == test["expected"]:
            passed += 1
    return passed, total
