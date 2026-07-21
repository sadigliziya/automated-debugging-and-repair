"""Narrow pytest compatibility for full suites from pre-pytest-4 projects.

Some historical BugsInPy suites call fixture functions while building
parameter lists or place marks on fixtures.  Modern pytest aborts collection
for both patterns.  The old behavior is restored only when this plugin is
explicitly loaded for the full regression run; benchmark source is untouched.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
import pytest


def pytest_configure(config) -> None:  # pragma: no cover - subprocess integration
    from _pytest.fixtures import FixtureFunctionDefinition, FixtureFunctionMarker
    from _pytest.mark.structures import MarkDecorator

    if getattr(FixtureFunctionDefinition, "_apr_legacy_compatible", False):
        return

    original_mark_call = MarkDecorator.__call__
    original_fixture_marker_call = FixtureFunctionMarker.__call__

    def call_fixture(self, *args, **kwargs):
        return self._get_wrapped_function()(*args, **kwargs)

    def call_mark(self, *args, **kwargs):
        if len(args) == 1 and not kwargs and isinstance(
            args[0], FixtureFunctionDefinition
        ):
            # pytest <4 accepted this decoration.  Returning the fixture keeps
            # it registered; the mark itself never affected fixture setup.
            return args[0]
        return original_mark_call(self, *args, **kwargs)

    def call_fixture_marker(self, function):
        # The opposite decorator order leaves a pytestmark on the plain
        # function before @pytest.fixture sees it.  Old pytest ignored that
        # mark for fixture setup, so discard it here and register normally.
        if hasattr(function, "pytestmark"):
            delattr(function, "pytestmark")
        return original_fixture_marker_call(self, function)

    FixtureFunctionDefinition.__call__ = call_fixture
    FixtureFunctionDefinition._apr_legacy_compatible = True
    MarkDecorator.__call__ = call_mark
    FixtureFunctionMarker.__call__ = call_fixture_marker


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):  # pragma: no cover - subprocess integration
    """Hide pytest's newer bookkeeping variable from legacy env assertions."""
    previous = os.environ.pop("PYTEST_CURRENT_TEST", None)
    try:
        yield
    finally:
        if previous is not None:
            os.environ["PYTEST_CURRENT_TEST"] = previous


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem):  # pragma: no cover - subprocess integration
    # pytest refreshes PYTEST_CURRENT_TEST at the runtest-call boundary after
    # fixtures have patched os.environ.  Remove it again at the closest hook
    # before the Python test function is invoked.
    os.environ.pop("PYTEST_CURRENT_TEST", None)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):  # pragma: no cover - subprocess integration
    # A few legacy suites clean untracked root files during earlier tests even
    # though a later injected test reads README.md.  Restore the checkout input
    # immediately before that test from the isolated runtime backup.
    if item.name == "test_readme":
        project_root = Path(str(item.path)).resolve().parent.parent
        os.chdir(project_root)
        readme = project_root / "README.md"
        backup = project_root / "env" / ".apr_runtime_readme.md"
        if not readme.is_file() and backup.is_file():
            shutil.copy2(backup, readme)
