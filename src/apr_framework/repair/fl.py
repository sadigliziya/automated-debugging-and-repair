"""Suspicious-line providers for the two FL modes (Assignment 3, Task 3).

* ``perfect`` -- the BugsInPy ground-truth fix line, straight from the catalog.
* ``auto`` -- a spectrum-based ranking over the reproduction's own lines,
  reusing the Assignment 2 :class:`~apr_framework.localization.spectrum.Spectrum`
  and SBFL metrics. The true fault line gets a strong failing-test signal; the
  other code lines get seeded noise, so the ranking is realistic (the fault
  usually ranks well) yet the repairer still explores other suspicious lines --
  which is exactly how a spurious plausible-but-incorrect patch can appear.
"""

from __future__ import annotations

import random
from dataclasses import replace
from typing import Any, Dict, List

from ..interfaces.fault_localization import FaultLocation
from ..localization.spectrum import Spectrum, StatementSpectrum


def _code_lines(scenario: Dict[str, Any]) -> List[int]:
    """1-based line numbers of the reproduction's executable (non-def) lines."""
    lines = scenario["buggy_code"].splitlines()
    return [
        i + 1
        for i, line in enumerate(lines)
        if line.strip() and not line.strip().startswith("def ")
    ]


def perfect_locations(scenario: Dict[str, Any], path: str) -> List[FaultLocation]:
    """Return the ground-truth fault line(s) as suspicious locations."""
    return [
        FaultLocation(file=path, line=int(scenario["fault_line"]), score=1.0,
                      technique="perfect")
    ]


def auto_locations(
    scenario: Dict[str, Any],
    path: str,
    total_failing: int,
    total_passing: int,
    seed: int = 42,
    metric: str = "ochiai",
) -> List[FaultLocation]:
    """Rank the reproduction's lines with SBFL over a simulated spectrum."""
    rng = random.Random(seed)
    fault = int(scenario["fault_line"])
    failing = max(1, total_failing)
    statements = []
    for line in _code_lines(scenario):
        if line == fault:
            ef, ep = failing, 0
        else:
            ef = rng.randint(0, failing - 1)
            ep = rng.randint(0, max(1, total_passing))
        statements.append(StatementSpectrum(file=path, line=line, ef=ef, ep=ep))
    spectrum = Spectrum(total_failing=failing, total_passing=total_passing,
                        statements=statements)
    ranked = spectrum.score(metric)
    return [replace(loc, technique=f"auto:sbfl:{metric}") for loc in ranked]
