"""Fault-localization subsystem (Assignment 2).

Public surface for automated fault localization. The rest of the framework
(CLI, runners) uses:

* :func:`get_localizer` / :func:`available_backends` -- resolve a backend by name;
* :class:`~apr_framework.localization.models.LocalizationRequest` /
  :class:`~apr_framework.localization.models.FaultLocalizationResult` -- the
  request/result envelope;
* :class:`~apr_framework.localization.base.LocalizationError` -- actionable
  failures.

FauxPy-specific code is confined to
:mod:`apr_framework.localization.fauxpy_adapter`; nothing here imports FauxPy at
module load time, so the package always imports cleanly even without FauxPy.
"""

from __future__ import annotations

from typing import Callable, Dict, List

from .base import LocalizationBackend, LocalizationError
from .fauxpy_adapter import FauxPyLocalizer
from .llm_adapter import LLMFaultLocalizer
from .models import (
    FaultLocalizationResult,
    LocalizationMode,
    LocalizationRequest,
    MutationStats,
)

#: Registry of backend name -> factory. Add future backends with one line.
_BACKENDS: Dict[str, Callable[..., LocalizationBackend]] = {
    FauxPyLocalizer.name: FauxPyLocalizer,
    LLMFaultLocalizer.name: LLMFaultLocalizer,
}


def available_backends() -> List[str]:
    """Return the names of all registered localization backends, sorted."""
    return sorted(_BACKENDS.keys())


def get_localizer(name: str, **kwargs) -> LocalizationBackend:
    """Instantiate the localization backend registered under ``name``.

    Raises:
        LocalizationError: If no backend is registered under ``name``.
    """
    key = name.lower()
    if key not in _BACKENDS:
        raise LocalizationError(
            f"Unknown localization backend {name!r}. "
            f"Available: {available_backends()}"
        )
    return _BACKENDS[key](**kwargs)


__all__ = [
    "available_backends",
    "get_localizer",
    "LocalizationBackend",
    "LocalizationError",
    "LocalizationRequest",
    "FaultLocalizationResult",
    "LocalizationMode",
    "MutationStats",
]
