"""Registry mapping benchmark names to their adapter classes.

A tiny registry keeps the CLI and evaluation runner decoupled from concrete
benchmark classes: they ask for ``"bugsinpy"`` and get an instance. Adding a new
benchmark in a future assignment is a one-line change here.
"""

from __future__ import annotations

from typing import Callable, Dict, List

from ..interfaces.benchmark import Benchmark
from .bugsinpy.adapter import BugsInPyBenchmark

# Map of benchmark name -> zero-argument factory.
_REGISTRY: Dict[str, Callable[[], Benchmark]] = {
    BugsInPyBenchmark.name: BugsInPyBenchmark,
}


def available_benchmarks() -> List[str]:
    """Return the names of all registered benchmarks, sorted."""
    return sorted(_REGISTRY.keys())


def get_benchmark(name: str) -> Benchmark:
    """Instantiate the benchmark adapter registered under ``name``.

    Raises:
        KeyError: If no benchmark is registered under ``name``.
    """
    if name not in _REGISTRY:
        raise KeyError(
            f"Unknown benchmark {name!r}. Available: {available_benchmarks()}"
        )
    return _REGISTRY[name]()
