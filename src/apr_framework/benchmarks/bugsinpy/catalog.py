"""Loader for the bundled offline BugsInPy catalog.

The catalog lets the framework answer ``list-projects`` / ``list-bugs`` / bug
metadata queries and drive the dummy evaluation *without* a full BugsInPy
checkout on disk. This keeps the CLI and the evaluation pipeline runnable on any
machine (important for the checkoff), while the real adapter transparently
prefers a live BugsInPy install when one is configured.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

_CATALOG_PATH = Path(__file__).with_name("catalog.json")


@lru_cache(maxsize=1)
def _load() -> Dict[str, Any]:
    """Read and cache the catalog JSON shipped with the package."""
    return json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))


def list_projects() -> List[str]:
    """Return all catalog project names, sorted case-insensitively."""
    return sorted(_load()["projects"].keys(), key=str.lower)


def project_exists(project: str) -> bool:
    return project in _load()["projects"]


def bug_count(project: str) -> int:
    """Return the number of bugs recorded for ``project``.

    Raises:
        KeyError: If ``project`` is unknown.
    """
    projects = _load()["projects"]
    if project not in projects:
        raise KeyError(project)
    return int(projects[project]["bug_count"])


def list_bugs(project: str) -> List[int]:
    """Return the 1-based bug ids for ``project``."""
    return list(range(1, bug_count(project) + 1))


def bug_details(project: str, bug_id: int) -> Optional[Dict[str, Any]]:
    """Return detailed metadata for a bug, or ``None`` if not catalogued.

    Only the pre-selected evaluation bugs carry full details; other bugs exist
    in the catalog by count only.
    """
    return _load()["bugs"].get(f"{project}/{bug_id}")


def oracle_patch(project: str, bug_id: int) -> Optional[str]:
    """Return the illustrative correct patch for a bug, if available."""
    details = bug_details(project, bug_id)
    return details.get("correct_patch") if details else None


def repair_scenario(project: str, bug_id: int) -> Optional[Dict[str, Any]]:
    """Return the self-contained repair reproduction for a bug (Assignment 3).

    The scenario carries a small buggy/fixed code snippet, the 1-based fault
    line within the snippet, the entry function name, and a few input->output
    tests. It lets the template repairer patch and run code in simulated mode.
    """
    details = bug_details(project, bug_id)
    return details.get("repair_scenario") if details else None


def faulty_locations(project: str, bug_id: int) -> Optional[List[Dict[str, Any]]]:
    """Return the ground-truth faulty locations for a bug, if catalogued."""
    details = bug_details(project, bug_id)
    return details.get("faulty_locations") if details else None
