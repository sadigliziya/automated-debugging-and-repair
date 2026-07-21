"""Ranking utilities and ground-truth evaluation metrics.

These helpers turn a ranked list of :class:`FaultLocation` into the numbers the
Assignment 2 evaluation reports: the **rank of the actual faulty line** (using
BugsInPy ground truth) and **Top-k accuracy**.
"""

from __future__ import annotations

from typing import Dict, List, Optional

from ..interfaces.fault_localization import FaultLocation


def _same_file(location_file: str, faulty_file: str) -> bool:
    """Match a result path against a ground-truth path, tolerating prefixes.

    FauxPy/BugsInPy paths may be absolute or project-relative, so we compare by
    suffix in both directions rather than requiring an exact string match.
    """
    a = location_file.replace("\\", "/")
    b = faulty_file.replace("\\", "/")
    return a.endswith(b) or b.endswith(a)


def rank_of_faulty_line(
    locations: List[FaultLocation],
    faulty_locations: List[Dict[str, object]],
) -> Optional[int]:
    """Return the 1-based rank of the best-ranked faulty line, or ``None``.

    "Best-ranked" = the smallest rank among all ground-truth faulty lines, which
    is the standard way to score a technique when a bug spans several lines.
    Returns ``None`` if no faulty line appears in ``locations`` at all.
    """
    faulty_keys = {
        (str(loc["file"]), int(loc["line"])) for loc in faulty_locations
    }
    best: Optional[int] = None
    for index, location in enumerate(locations, start=1):
        for faulty_file, faulty_line in faulty_keys:
            if location.line == faulty_line and _same_file(
                location.file, faulty_file
            ):
                if best is None or index < best:
                    best = index
    return best


def top_k_hit(
    locations: List[FaultLocation],
    faulty_locations: List[Dict[str, object]],
    k: int,
) -> bool:
    """Return ``True`` if a faulty line is within the top ``k`` ranked locations."""
    rank = rank_of_faulty_line(locations, faulty_locations)
    return rank is not None and rank <= k


def accuracy_at_k(
    ranks: List[Optional[int]],
    k: int,
) -> float:
    """Top-k accuracy over several bugs: fraction with a faulty line in top ``k``.

    Bugs whose rank is ``None`` (faulty line never localized) count as misses.
    Returns ``0.0`` for an empty input.
    """
    if not ranks:
        return 0.0
    hits = sum(1 for r in ranks if r is not None and r <= k)
    return hits / len(ranks)
