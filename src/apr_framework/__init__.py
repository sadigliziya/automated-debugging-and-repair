"""apr_framework - a modular Automated Program Repair (APR) framework.

This package provides the first iteration of an APR framework developed for the
"Automated Debugging and Repair" course (Ruhr University Bochum). It is designed
to grow over the semester, so the public surface is organised around a small set
of stable, abstract interfaces (see :mod:`apr_framework.interfaces`) with
concrete implementations plugged in behind them.

Currently implemented:

* :class:`~apr_framework.benchmarks.bugsinpy.adapter.BugsInPyBenchmark` -- a
  benchmark adapter for BugsInPy that hides the raw ``bugsinpy-*`` shell
  commands behind a typed Python API.
* :class:`~apr_framework.repair.dummy.DummyRepair` -- a placeholder repair
  component used to exercise the evaluation pipeline end-to-end.
* :class:`~apr_framework.evaluation.runner.DefaultEvaluationRunner` -- an
  evaluation runner that produces structured, reproducible run artifacts.
* :mod:`apr_framework.localization` (Assignment 02) -- automated fault
  localization wrapping FauxPy behind the framework's own backend interface,
  with SBFL metric extensions, an MBFL mutant-selection strategy, and a hybrid
  SBFL+MBFL technique.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.1.0"
