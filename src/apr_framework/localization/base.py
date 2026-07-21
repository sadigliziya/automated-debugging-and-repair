"""The framework's own fault-localization backend interface (Assignment 2).

This is the abstraction the rest of the framework talks to. A *backend* (such as
the FauxPy adapter) takes a fully-specified :class:`LocalizationRequest` and
returns a :class:`FaultLocalizationResult`. Callers -- the CLI, the localization
runner, the evaluation runner -- depend only on this contract, never on FauxPy.

It complements the coarser Assignment 1 :class:`FaultLocalizer` skeleton (which
returns a bare list of locations): a backend can drive multiple technique
families and carries the request/result envelope needed for structured logging
and artifacts.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from .models import FaultLocalizationResult, LocalizationRequest


class LocalizationError(RuntimeError):
    """Raised when a localization cannot be performed.

    Used for actionable, user-facing failures -- e.g. FauxPy or BugsInPy is not
    installed while a *real* run was requested, or an unknown metric/technique
    was selected. Carrying a clear message is intentional: the framework must
    never fail silently.
    """


class LocalizationBackend(ABC):
    """Contract implemented by every fault-localization backend."""

    #: Stable, lowercase identifier used by the registry and the CLI.
    name: str = "localization-backend"

    @abstractmethod
    def is_available(self) -> bool:
        """Return ``True`` if the backend can run in *real* (non-simulated) mode.

        For the FauxPy adapter this means FauxPy is importable and a BugsInPy
        checkout is reachable.
        """

    @abstractmethod
    def localize(self, request: LocalizationRequest) -> FaultLocalizationResult:
        """Run fault localization for ``request`` and return a structured result.

        Implementations must not raise for an *empty* result; they should return
        a result whose ``status`` reflects the outcome. They may raise
        :class:`LocalizationError` for un-runnable configurations (bad metric,
        real mode requested but tools missing, ...).
        """


def unavailable_message(backend: str) -> str:
    """Build the standard, actionable "backend not available" error message."""
    return (
        f"The {backend!r} backend is not available in real mode: FauxPy and/or a "
        f"BugsInPy checkout could not be found. Either install them (see the "
        f"README 'FauxPy setup' section) or re-run with --simulated to use the "
        f"deterministic offline spectrum."
    )
