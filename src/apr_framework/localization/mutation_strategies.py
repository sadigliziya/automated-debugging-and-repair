"""Mutant-selection strategies for MBFL (Assignment 2, Task 3).

Mutation-Based Fault Localization is precise but *expensive*: it generates many
mutants and re-runs the test suite against each one. A **mutant-selection
strategy** cuts that cost by evaluating only a subset of the generated mutants.

The strategy is deliberately a *separate concept* from the MBFL **technique**
(Metallaxis / Muse, which decide how mutant kill-info becomes a suspiciousness
score). A strategy just answers: "given all generated mutants and a budget,
which ones do we actually run?" -- so any strategy composes with any technique.

The recommended, simplest strategy is :class:`RandomBudgetStrategy` (pick at most
``budget`` mutants uniformly at random, with a fixed seed for reproducibility).
:class:`AllMutantsStrategy` is the no-selection baseline used for comparison.
"""

from __future__ import annotations

import random
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional


@dataclass(frozen=True)
class Mutant:
    """A single generated mutant.

    Attributes:
        mutant_id: Stable identifier (unique within a run).
        file: Source file the mutant modifies.
        line: 1-based line the mutation is applied to.
        operator: Mutation operator name (e.g. ``"AOR"`` arithmetic-operator
            replacement, ``"ROR"`` relational-operator replacement).
    """

    mutant_id: str
    file: str
    line: int
    operator: str


class MutationStrategy(ABC):
    """Contract for choosing which generated mutants to evaluate."""

    name: str = "mutation-strategy"

    @abstractmethod
    def select(
        self,
        mutants: List[Mutant],
        budget: Optional[int],
        rng: random.Random,
    ) -> List[Mutant]:
        """Return the subset of ``mutants`` to evaluate under ``budget``.

        Args:
            mutants: All generated mutants.
            budget: Maximum number to evaluate; ``None`` means "no limit".
            rng: Seeded RNG, so selection is reproducible.
        """


class AllMutantsStrategy(MutationStrategy):
    """Baseline: evaluate every generated mutant (no cost reduction).

    This is what plain FauxPy MBFL effectively does; it is the reference point
    the budgeted strategies are compared against.
    """

    name = "all"

    def select(
        self,
        mutants: List[Mutant],
        budget: Optional[int],
        rng: random.Random,
    ) -> List[Mutant]:
        return list(mutants)


class RandomBudgetStrategy(MutationStrategy):
    """Evaluate at most ``budget`` mutants, chosen uniformly at random.

    The recommended strategy for this assignment: it is simple, unbiased, and
    -- because the RNG is seeded from the request -- fully reproducible. If the
    budget is ``None`` or exceeds the number of mutants, all mutants are kept.
    """

    name = "random"

    def select(
        self,
        mutants: List[Mutant],
        budget: Optional[int],
        rng: random.Random,
    ) -> List[Mutant]:
        if budget is None or budget >= len(mutants):
            return list(mutants)
        if budget <= 0:
            return []
        return rng.sample(mutants, budget)


#: Registry of selectable strategies by name.
_STRATEGIES: Dict[str, Callable[[], MutationStrategy]] = {
    AllMutantsStrategy.name: AllMutantsStrategy,
    RandomBudgetStrategy.name: RandomBudgetStrategy,
}


def available_strategies() -> List[str]:
    """Return all registered mutation-strategy names, sorted."""
    return sorted(_STRATEGIES.keys())


def get_mutation_strategy(name: str) -> MutationStrategy:
    """Instantiate the mutation strategy registered under ``name``.

    Raises:
        KeyError: If no strategy is registered under ``name``.
    """
    key = name.lower()
    if key not in _STRATEGIES:
        raise KeyError(
            f"Unknown mutation strategy {name!r}. "
            f"Available: {available_strategies()}"
        )
    return _STRATEGIES[key]()
