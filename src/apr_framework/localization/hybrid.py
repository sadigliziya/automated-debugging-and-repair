"""Hybrid SBFL + MBFL combination (Assignment 2, Task 4).

SBFL is cheap but noisy; MBFL is expensive but usually more precise. A hybrid
technique tries to keep the best of both by fusing their per-location scores.

We use the simplest defensible fusion -- a **weighted sum of min-max normalised
scores**:

.. math::
    \\text{hybrid} = \\alpha \\cdot \\widehat{s}_{\\text{SBFL}}
                   + (1 - \\alpha) \\cdot \\widehat{s}_{\\text{MBFL}}

Normalisation is essential because SBFL and MBFL scores live on different, often
incomparable scales (e.g. D* can exceed 1; Ochiai is in ``[0, 1]``); adding raw
scores would let whichever technique has the larger numeric range dominate.
``alpha`` is configurable so the balance can be tuned per experiment.
"""

from __future__ import annotations

from typing import Dict, List, Tuple

from ..interfaces.fault_localization import FaultLocation

#: A location is keyed by (file, line) when fusing two rankings.
LocationKey = Tuple[str, int]


def normalize_scores(
    locations: List[FaultLocation],
) -> Dict[LocationKey, float]:
    """Min-max normalise scores into ``[0, 1]`` keyed by (file, line).

    If every score is identical (including the empty case), all normalised
    scores are ``0.0`` -- a degenerate ranking carries no information to
    contribute to the fusion.
    """
    if not locations:
        return {}
    scores = [loc.score for loc in locations]
    lo, hi = min(scores), max(scores)
    span = hi - lo
    if len(locations) == 1:
        only = locations[0]
        return {(only.file, only.line): 1.0 if only.score != 0 else 0.0}
    normalised: Dict[LocationKey, float] = {}
    for loc in locations:
        value = 0.0 if span == 0 else (loc.score - lo) / span
        normalised[(loc.file, loc.line)] = value
    return normalised


def combine_hybrid(
    sbfl_locations: List[FaultLocation],
    mbfl_locations: List[FaultLocation],
    alpha: float,
) -> List[FaultLocation]:
    """Fuse SBFL and MBFL rankings into one, ranked most-suspicious first.

    Args:
        sbfl_locations: Ranked SBFL result.
        mbfl_locations: Ranked MBFL result.
        alpha: Weight on the normalised SBFL score, in ``[0, 1]``. MBFL receives
            ``1 - alpha``. ``alpha = 1`` reproduces pure SBFL; ``0`` pure MBFL.

    Returns:
        A fused, ranked list of :class:`FaultLocation`. A location present in
        only one technique contributes ``0.0`` from the other, so it is not
        unfairly boosted. Ties break deterministically by (file, line).
    """
    alpha = min(1.0, max(0.0, alpha))
    sbfl_norm = normalize_scores(sbfl_locations)
    mbfl_norm = normalize_scores(mbfl_locations)

    # Preserve richer metadata/function info from whichever result has it.
    info: Dict[LocationKey, FaultLocation] = {}
    for loc in sbfl_locations:
        info[(loc.file, loc.line)] = loc
    for loc in mbfl_locations:
        info.setdefault((loc.file, loc.line), loc)

    fused: List[FaultLocation] = []
    for key in set(sbfl_norm) | set(mbfl_norm):
        s = sbfl_norm.get(key, 0.0)
        m = mbfl_norm.get(key, 0.0)
        hybrid_score = alpha * s + (1.0 - alpha) * m
        base = info[key]
        fused.append(
            FaultLocation(
                file=key[0],
                line=key[1],
                score=hybrid_score,
                function=base.function,
                technique="hybrid",
                metadata={
                    "sbfl_norm": round(s, 6),
                    "mbfl_norm": round(m, 6),
                    "alpha": alpha,
                },
            )
        )
    fused.sort(key=lambda loc: (-loc.score, loc.file, loc.line))
    return fused
