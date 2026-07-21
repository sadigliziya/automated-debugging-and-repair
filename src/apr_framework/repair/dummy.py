"""A dummy repair component used to exercise the pipeline end-to-end.

As required by the assignment, this repairer makes a random choice per bug:

* with probability ``correct_probability`` it returns the hard-coded correct
  (oracle) solution for the bug, or
* otherwise it returns "no fix" -- i.e. it leaves the original buggy program
  unchanged.

It exists purely to validate the evaluation runner and the surrounding
plumbing; real search-/template-/LLM-based repairers will implement the same
:class:`RepairAlgorithm` contract in later assignments.
"""

from __future__ import annotations

import random
from typing import Optional

from ..interfaces.repair import RepairAlgorithm, RepairContext
from ..models import RepairResult


class DummyRepair(RepairAlgorithm):
    """Randomly returns the oracle fix or no fix at all."""

    name = "dummy"

    def __init__(
        self,
        correct_probability: float = 0.5,
        rng: Optional[random.Random] = None,
    ) -> None:
        """Args:
        correct_probability: Probability of returning the correct fix. Clamped
            to ``[0.0, 1.0]``.
        rng: Optional seeded RNG for reproducible coin flips. When omitted a
            fresh, unseeded :class:`random.Random` is used.
        """
        self.correct_probability = min(1.0, max(0.0, correct_probability))
        self._rng = rng or random.Random()

    def repair(self, context: RepairContext) -> RepairResult:
        """Flip a coin and either return the oracle patch or "no fix"."""
        bug = context.bug
        draw = self._rng.random()
        returns_fix = draw < self.correct_probability

        if returns_fix and context.oracle_patch:
            return RepairResult(
                strategy=self.name,
                applied=True,
                is_correct_fix=True,
                patch=context.oracle_patch,
                summary=(
                    f"Returned the known-correct patch for "
                    f"{bug.project}#{bug.bug_id} (draw={draw:.3f})."
                ),
            )

        # Either the coin said "no fix", or no oracle patch is catalogued.
        reason = (
            "coin flip chose no fix"
            if not returns_fix
            else "no oracle patch available"
        )
        return RepairResult(
            strategy=self.name,
            applied=False,
            is_correct_fix=False,
            patch=None,
            summary=(
                f"Returned the original buggy program for "
                f"{bug.project}#{bug.bug_id} ({reason}, draw={draw:.3f})."
            ),
        )
