"""Program *spectrum* representation and SBFL scoring.

A spectrum is the coverage evidence SBFL consumes: for every executable
statement, how many failing/passing tests ran it. This module is deliberately
benchmark- and tool-neutral -- it does not know about FauxPy or BugsInPy. The
adapter is responsible for *producing* a :class:`Spectrum` (by parsing real
FauxPy coverage, or by synthesising one from catalog metadata); this module only
*scores* it with the metrics from :mod:`apr_framework.localization.metrics`.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Dict, List, Optional

from ..interfaces.fault_localization import FaultLocation
from . import metrics


@dataclass
class StatementSpectrum:
    """Per-statement coverage counts within a suite.

    Only the *executing* counts are stored; the complementary "not executing"
    counts are derived from the suite totals on the owning :class:`Spectrum`.
    """

    file: str
    line: int
    ef: int  # failing tests that execute this statement
    ep: int  # passing tests that execute this statement
    function: Optional[str] = None


@dataclass
class Spectrum:
    """A full program spectrum: suite totals plus per-statement coverage."""

    total_failing: int
    total_passing: int
    statements: List[StatementSpectrum]

    def score(self, metric_name: str) -> List[FaultLocation]:
        """Rank every statement by a named SBFL metric, most suspicious first.

        Ties are broken deterministically by (file, line) so results are stable
        and reproducible across runs and platforms.
        """
        metric = metrics.get_metric(metric_name)
        locations: List[FaultLocation] = []
        for stmt in self.statements:
            nf = self.total_failing - stmt.ef
            np = self.total_passing - stmt.ep
            suspiciousness = metric(stmt.ef, stmt.ep, nf, np)
            locations.append(
                FaultLocation(
                    file=stmt.file,
                    line=stmt.line,
                    score=suspiciousness,
                    function=stmt.function,
                    technique=f"sbfl:{metric_name}",
                    metadata={"ef": stmt.ef, "ep": stmt.ep, "nf": nf, "np": np},
                )
            )
        locations.sort(key=lambda loc: (-loc.score, loc.file, loc.line))
        return locations


def simulate_spectrum(
    *,
    faulty_locations: List[Dict[str, object]],
    total_failing: int,
    total_passing: int,
    seed: int,
    statements_per_file: int = 40,
) -> Spectrum:
    """Synthesise a deterministic, plausible spectrum for offline/simulated runs.

    When neither FauxPy nor BugsInPy is available we still want the *whole*
    pipeline (metrics, MBFL, hybrid, ranking, evaluation) to run end-to-end and
    produce meaningful, reproducible artifacts. We build a spectrum in which:

    * the catalogued **faulty line(s)** are executed by *all* failing tests and
      only a few passing tests -- a strong (but not perfect) fault signal;
    * other statements in the faulty file, and in a couple of unrelated files,
      get randomised-but-seeded coverage, injecting realistic noise so that
      different metrics genuinely disagree on the ranking.

    Because the faulty lines come from the benchmark ground truth, the simulated
    spectrum stays consistent with the rank computation in
    :mod:`apr_framework.localization.ranking`.

    Args:
        faulty_locations: Ground-truth locations, each ``{"file", "line"}``.
        total_failing / total_passing: Suite sizes to simulate.
        seed: RNG seed; identical inputs always yield the identical spectrum.
        statements_per_file: How many candidate statements to fabricate per file.

    Returns:
        A :class:`Spectrum` ready to be scored by any SBFL metric.
    """
    rng = random.Random(seed)
    faulty_files = [str(loc["file"]) for loc in faulty_locations]
    faulty_keys = {(str(loc["file"]), int(loc["line"])) for loc in faulty_locations}

    # A couple of plausible "distractor" files so ranking has to discriminate.
    files = list(dict.fromkeys(faulty_files)) or ["src/module.py"]
    files += [f"src/util_{i}.py" for i in range(1, 3)]

    statements: List[StatementSpectrum] = []
    for file in files:
        # Anchor fabricated line numbers around the faulty line where possible.
        anchor = next(
            (int(loc["line"]) for loc in faulty_locations if str(loc["file"]) == file),
            rng.randint(20, 80),
        )
        start = max(1, anchor - statements_per_file // 2)
        for line in range(start, start + statements_per_file):
            if (file, line) in faulty_keys:
                # The real fault: every failing test hits it; few passing tests.
                ef = total_failing
                ep = rng.randint(0, max(0, total_passing // 4))
            else:
                # Noise: most lines weakly (or not) linked to the failures.
                ef = rng.randint(0, total_failing)
                # Popular utility lines are run by many passing tests.
                ep = rng.randint(0, total_passing)
            statements.append(
                StatementSpectrum(file=file, line=line, ef=ef, ep=ep)
            )

    return Spectrum(
        total_failing=total_failing,
        total_passing=total_passing,
        statements=statements,
    )
