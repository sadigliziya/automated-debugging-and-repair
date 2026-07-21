"""Ranking heuristics for plausible patches (Assignment 3, Task 4).

Given the plausible patches (plus their FL scores), return them in a preferred
order. The default heuristic is **patch simplicity** -- fewest changed lines
first -- which is a strong, well-known default for template APR, tie-broken by
fault-localization suspiciousness and then generation order. Other selectable
strategies let the evaluation compare against generation order.
"""

from __future__ import annotations

from typing import List

from .models import PatchEvaluation

RANKERS = ("simplicity", "fl_score", "generation")


def _key(strategy: str):
    if strategy == "simplicity":
        # Character-level edit size first: every single-line template edit has
        # the same line count, so line count alone cannot order them.
        return lambda e: (
            e.candidate.edit_distance,
            e.candidate.changed_lines,
            -e.fl_score,
            e.generation_rank,
        )
    if strategy == "fl_score":
        return lambda e: (-e.fl_score, e.candidate.edit_distance, e.generation_rank)
    if strategy == "generation":
        return lambda e: e.generation_rank
    raise ValueError(f"Unknown ranker {strategy!r}. Available: {list(RANKERS)}")


def rank_patches(
    evaluations: List[PatchEvaluation], strategy: str = "simplicity"
) -> List[PatchEvaluation]:
    """Return the plausible patches ordered by ``strategy`` (best first)."""
    plausible = [e for e in evaluations if e.plausible]
    ranked = sorted(plausible, key=_key(strategy))
    for i, e in enumerate(ranked, start=1):
        e.ranked_rank = i
    return ranked


def rank_candidates(
    evaluations: List[PatchEvaluation], strategy: str = "simplicity"
) -> List[PatchEvaluation]:
    """Return *all* candidates ordered by ``strategy`` (best first).

    Ranking only the plausible patches is the right thing to show a developer,
    but on bugs where the suite admits a single plausible patch it makes the
    ranker's effect unmeasurable (the one patch is always rank 1). Ranking the
    whole candidate set gives a meaningful comparison for Task 4: how far the
    ranker moves the correct patch up from its generation position.
    """
    return sorted(evaluations, key=_key(strategy))


def first_correct_rank(evaluations: List[PatchEvaluation]) -> "int | None":
    """1-based position of the first correct patch in ``evaluations`` order."""
    for i, e in enumerate(evaluations, start=1):
        if e.correct:
            return i
    return None
