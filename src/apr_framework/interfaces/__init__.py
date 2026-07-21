"""Abstract interfaces for the framework's pluggable components.

The whole framework is organised around these five abstractions. Concrete
implementations (benchmark adapters, repair algorithms, ...) depend only on
these stable contracts, which is what makes the system modular and extensible in
later assignments.

* :class:`Benchmark` -- integration with a defect benchmark (BugsInPy, ...).
* :class:`FaultLocalizer` -- ranks suspicious code locations (future work).
* :class:`RepairAlgorithm` -- proposes patches for a bug.
* :class:`EvaluationRunner` -- orchestrates the repair pipeline and produces
  structured artifacts.
* :class:`ReportGenerator` -- renders human-readable reports from results.
"""

from __future__ import annotations

from .benchmark import Benchmark
from .evaluation import EvaluationRunner
from .fault_localization import FaultLocalizer, FaultLocation
from .repair import RepairAlgorithm, RepairContext
from .report import ReportGenerator

__all__ = [
    "Benchmark",
    "FaultLocalizer",
    "FaultLocation",
    "RepairAlgorithm",
    "RepairContext",
    "EvaluationRunner",
    "ReportGenerator",
]
