"""Pytest hook that applies the framework's real MBFL mutant budget.

FauxPy generates a concrete list of mutants and immediately validates all of
them.  Loading this module with ``pytest -p`` wraps that boundary: the complete
list is measured, a deterministic subset is returned to FauxPy, and the actual
validation call is timed.  The hook is inert unless ``APR_MBFL_STATS`` is set.
"""

from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path
from typing import Any, Dict


def _write_stats(path: Path, updates: Dict[str, Any]) -> None:
    data: Dict[str, Any] = {}
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
    data.update(updates)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def pytest_configure(config) -> None:  # pragma: no cover - exercised by subprocess
    stats_value = os.environ.get("APR_MBFL_STATS")
    if not stats_value:
        return

    from fauxpy.fault_localization.mbfl.mbfl_run_manager import MbflRunManager
    from fauxpy.fault_localization.mbfl.mutation_manager import MutationManager

    stats_path = Path(stats_value).resolve()
    strategy = os.environ.get("APR_MBFL_STRATEGY", "random").lower()
    budget_text = os.environ.get("APR_MBFL_BUDGET", "")
    budget = int(budget_text) if budget_text else None
    seed = int(os.environ.get("APR_MBFL_SEED", "42"))

    original_generate = MutationManager.get_all_mutants_for_failing_line_number_list
    original_validate = MbflRunManager.run_all_mutants_store_db

    def selected_generate(self, failing_lines):
        started = time.perf_counter()
        generated = list(original_generate(self, failing_lines))
        generation_time = time.perf_counter() - started
        if strategy == "all" or budget is None or budget >= len(generated):
            selected = generated
        elif budget <= 0:
            selected = []
        elif strategy == "random":
            selected = random.Random(seed).sample(generated, budget)
        else:
            raise ValueError(f"unsupported APR MBFL strategy: {strategy}")
        # IDs are reset because FauxPy uses them as stable database keys.
        for index, mutant in enumerate(selected):
            mutant.set_id(f"M{index}")
        _write_stats(stats_path, {
            "generated_mutants": len(generated),
            "selected_mutants": len(selected),
            "generation_time_seconds": generation_time,
            "strategy": strategy,
            "budget": budget,
            "seed": seed,
        })
        return selected

    def measured_validate(self, mutants, *args, **kwargs):
        started = time.perf_counter()
        try:
            return original_validate(self, mutants, *args, **kwargs)
        finally:
            _write_stats(stats_path, {
                "evaluated_mutants": len(mutants),
                "validation_time_seconds": time.perf_counter() - started,
            })

    MutationManager.get_all_mutants_for_failing_line_number_list = selected_generate
    MbflRunManager.run_all_mutants_store_db = measured_validate
