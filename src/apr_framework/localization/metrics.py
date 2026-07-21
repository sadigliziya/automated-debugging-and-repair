"""Spectrum-Based Fault Localization (SBFL) suspiciousness metrics.

Every SBFL metric is a pure function of a statement's *spectrum* -- the four
counts that describe how the failing/passing test suite exercised it:

======  =============================================================
symbol  meaning
======  =============================================================
``ef``  number of **failing** tests that **execute** the statement
``ep``  number of **passing** tests that **execute** the statement
``nf``  number of **failing** tests that do **not** execute the statement
``np``  number of **passing** tests that do **not** execute the statement
======  =============================================================

Keeping the formulas in one dependency-free module (with a registry) means the
rest of the framework -- the FauxPy adapter, the hybrid combiner, the CLI --
never hard-codes a formula; it selects one by name. This is what lets us add new
metrics (Assignment 2) without touching their callers.

Assignment 2 contributes two metrics on top of the ones FauxPy already ships
(Tarantula, Ochiai, DStar, Jaccard):

* :func:`kulczynski2` -- an existing literature metric **not** built into FauxPy.
* :func:`custom` -- a small, explainable metric invented for this assignment.

The four FauxPy-equivalent formulas are also re-implemented here so that our own
SBFL pipeline can rank locations with any metric uniformly (and so a grader can
compare "our Ochiai" against "our Kulczynski2" on identical spectra).
"""

from __future__ import annotations

import math
from typing import Callable, Dict, List

#: A metric maps a spectrum ``(ef, ep, nf, np)`` to a suspiciousness score.
#: Higher scores mean "more likely to be faulty". Scores are only ever compared
#: *relatively* (for ranking), so their absolute scale is unimportant.
SbflMetric = Callable[[int, int, int, int], float]


def _safe_div(numerator: float, denominator: float) -> float:
    """Divide, returning ``0.0`` when the denominator is zero.

    SBFL formulas routinely produce ``0/0`` for statements that no failing test
    touches; treating those as ``0.0`` (not suspicious) is the standard,
    well-behaved convention and avoids ``ZeroDivisionError``.
    """
    if denominator == 0:
        return 0.0
    return numerator / denominator


# ---------------------------------------------------------------------------
# Metrics already provided by FauxPy (re-implemented for a uniform pipeline).
# These are NOT the Assignment 2 extension; they exist so every metric can be
# selected through the same registry and compared on identical spectra.
# ---------------------------------------------------------------------------

def tarantula(ef: int, ep: int, nf: int, np: int) -> float:
    """Tarantula (Jones & Harrold, 2005).

    ``(ef / (ef + nf)) / ((ef / (ef + nf)) + (ep / (ep + np)))``
    """
    failing_ratio = _safe_div(ef, ef + nf)
    passing_ratio = _safe_div(ep, ep + np)
    return _safe_div(failing_ratio, failing_ratio + passing_ratio)


def ochiai(ef: int, ep: int, nf: int, np: int) -> float:
    """Ochiai (Abreu et al., 2007): ``ef / sqrt((ef + nf) * (ef + ep))``."""
    denominator = math.sqrt((ef + nf) * (ef + ep))
    return _safe_div(ef, denominator)


def dstar(ef: int, ep: int, nf: int, np: int, *, star: int = 2) -> float:
    """DStar / D* (Wong et al., 2014): ``ef**star / (ep + nf)``.

    The default exponent ``star = 2`` (i.e. D*2) is the value most commonly
    reported in the literature.
    """
    return _safe_div(float(ef) ** star, ep + nf)


def jaccard(ef: int, ep: int, nf: int, np: int) -> float:
    """Jaccard: ``ef / (ef + nf + ep)``."""
    return _safe_div(ef, ef + nf + ep)


# ---------------------------------------------------------------------------
# Assignment 2 extension metric #1: an existing literature metric that FauxPy
# does NOT implement.
# ---------------------------------------------------------------------------

def kulczynski2(ef: int, ep: int, nf: int, np: int) -> float:
    """Kulczynski2 -- a literature SBFL metric not built into FauxPy.

    It is the arithmetic mean of two conditional "hit rates":

    * ``ef / (ef + nf)`` -- of all *failing* tests, the fraction that execute
      the statement (recall-like: does failure imply this line ran?).
    * ``ef / (ef + ep)`` -- of all tests *executing* the statement, the fraction
      that fail (precision-like: does running this line imply failure?).

    .. math::
        \\text{Kulczynski2} = \\tfrac{1}{2}\\left(
            \\frac{ef}{ef + nf} + \\frac{ef}{ef + ep}\\right)

    Balancing recall and precision makes it robust when a fault is exercised by
    many passing tests as well (where pure recall metrics over-rank), which is
    why it appears in SBFL benchmark studies. It is a natural, easily explained
    complement to FauxPy's built-ins.
    """
    recall_like = _safe_div(ef, ef + nf)
    precision_like = _safe_div(ef, ef + ep)
    return 0.5 * (recall_like + precision_like)


# ---------------------------------------------------------------------------
# Assignment 2 extension metric #2: a custom metric invented for this sheet.
# ---------------------------------------------------------------------------

def custom(ef: int, ep: int, nf: int, np: int) -> float:
    """A custom, deliberately simple and explainable suspiciousness metric.

    .. math::
        \\text{custom} = \\frac{ef^2}{(ef + ep + 1)\\,(ef + nf + 1)}

    Design rationale (three intuitions, one formula):

    * **Reward failing coverage, super-linearly.** The ``ef**2`` numerator makes
      a statement that many failing tests execute grow in suspiciousness faster
      than linearly -- strongly favouring lines on the actual failing paths.
    * **Penalise "popular" statements.** The ``(ef + ep + 1)`` factor divides by
      how many tests execute the line at all, so statements also run by *many
      passing* tests (utility code, hot paths) are pushed down -- they are common
      and therefore weak fault signals.
    * **Reward completeness across failures.** The ``(ef + nf + 1)`` factor
      relates ``ef`` to the total number of failing tests, so a line executed by
      only a few of the failing tests scores lower than one executed by all.
    * **+1 smoothing** on both denominator factors avoids division by zero and
      gently damps scores for statements with tiny support (few tests), reducing
      noise from under-observed lines -- no separate ``_safe_div`` needed.

    It behaves like an Ochiai/precision hybrid but is trivial to reason about at
    the checkoff: "failing coverage squared, damped by total coverage".
    """
    return (float(ef) ** 2) / ((ef + ep + 1) * (ef + nf + 1))


# ---------------------------------------------------------------------------
# Registry + selection helpers
# ---------------------------------------------------------------------------

#: Metrics that FauxPy already ships (exposed for uniform selection/comparison).
FAUXPY_BUILTIN_METRICS: Dict[str, SbflMetric] = {
    "tarantula": tarantula,
    "ochiai": ochiai,
    "dstar": dstar,
    "jaccard": jaccard,
}

#: The two metrics contributed by Assignment 2.
EXTENSION_METRICS: Dict[str, SbflMetric] = {
    "kulczynski2": kulczynski2,
    "custom": custom,
}

#: Full registry of selectable SBFL metrics (built-ins + extensions).
METRICS: Dict[str, SbflMetric] = {**FAUXPY_BUILTIN_METRICS, **EXTENSION_METRICS}


def available_metrics() -> List[str]:
    """Return all selectable metric names, sorted alphabetically."""
    return sorted(METRICS.keys())


def is_extension_metric(name: str) -> bool:
    """Return ``True`` if ``name`` is an Assignment 2 extension metric."""
    return name.lower() in EXTENSION_METRICS


def get_metric(name: str) -> SbflMetric:
    """Look up a metric function by (case-insensitive) name.

    Raises:
        KeyError: If ``name`` is not a registered metric. The message lists the
            available names so the CLI can surface a helpful error.
    """
    key = name.lower()
    if key not in METRICS:
        raise KeyError(
            f"Unknown SBFL metric {name!r}. Available: {available_metrics()}"
        )
    return METRICS[key]


def score(name: str, ef: int, ep: int, nf: int, np: int) -> float:
    """Convenience: compute metric ``name`` on a single spectrum tuple."""
    return get_metric(name)(ef, ep, nf, np)
