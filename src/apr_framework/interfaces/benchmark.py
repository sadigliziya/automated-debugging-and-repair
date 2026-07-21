"""Abstract interface for benchmark integrations.

A *benchmark* provides access to a curated set of real-world bugs. The interface
deliberately mirrors the lifecycle of working with such a benchmark -- discover
projects and bugs, check a bug out into a workspace, prepare its environment,
and run its tests -- while hiding tool-specific mechanics (shell commands, on
-disk layout) behind typed methods.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import List, Union

from ..models import BugInfo, CheckoutResult, TestResult


class Benchmark(ABC):
    """Contract implemented by every benchmark adapter (e.g. BugsInPy).

    Implementations must not leak benchmark-specific commands to callers; the
    CLI and evaluation runner interact with benchmarks exclusively through this
    interface.
    """

    #: Stable, lowercase identifier used by the registry and the CLI.
    name: str = "benchmark"

    @abstractmethod
    def list_projects(self) -> List[str]:
        """Return the names of all available projects, sorted alphabetically."""

    @abstractmethod
    def list_bugs(self, project: str) -> List[int]:
        """Return the available bug ids for ``project``.

        Raises:
            KeyError: If ``project`` is not part of this benchmark.
        """

    @abstractmethod
    def get_bug(self, project: str, bug_id: int) -> BugInfo:
        """Return metadata for a single bug.

        Raises:
            KeyError: If the project/bug combination is unknown.
        """

    @abstractmethod
    def checkout(
        self, project: str, bug_id: int, workdir: Union[str, Path]
    ) -> CheckoutResult:
        """Check the (buggy) version of a bug out into ``workdir``."""

    @abstractmethod
    def prepare(
        self, project: str, bug_id: int, workdir: Union[str, Path]
    ) -> bool:
        """Prepare/compile the checked-out environment if the benchmark needs it.

        Returns ``True`` on success. For benchmarks that require no preparation
        step this may be a no-op that returns ``True``.
        """

    @abstractmethod
    def run_tests(
        self, project: str, bug_id: int, workdir: Union[str, Path]
    ) -> TestResult:
        """Run the bug's relevant test suite and return a structured result."""
