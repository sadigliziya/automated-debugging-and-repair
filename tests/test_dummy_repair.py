"""Tests for the dummy repair component."""

from __future__ import annotations

import random
from pathlib import Path

from apr_framework.interfaces.repair import RepairContext
from apr_framework.models import BugInfo
from apr_framework.repair.dummy import DummyRepair


def make_context(oracle: str = "PATCH") -> RepairContext:
    return RepairContext(
        bug=BugInfo(project="cookiecutter", bug_id=3),
        workdir=Path("."),
        oracle_patch=oracle,
    )


def test_always_fixes_when_probability_is_one():
    repairer = DummyRepair(correct_probability=1.0, rng=random.Random(0))
    result = repairer.repair(make_context())
    assert result.is_correct_fix
    assert result.applied
    assert result.patch == "PATCH"


def test_never_fixes_when_probability_is_zero():
    repairer = DummyRepair(correct_probability=0.0, rng=random.Random(0))
    result = repairer.repair(make_context())
    assert not result.is_correct_fix
    assert not result.applied
    assert result.patch is None


def test_no_oracle_patch_means_no_fix_even_if_coin_says_fix():
    repairer = DummyRepair(correct_probability=1.0, rng=random.Random(0))
    result = repairer.repair(make_context(oracle=None))
    assert not result.is_correct_fix
    assert not result.applied


def test_is_reproducible_with_seed():
    ctx = make_context()
    a = [DummyRepair(0.5, random.Random(42)).repair(ctx).is_correct_fix
         for _ in range(5)]
    b = [DummyRepair(0.5, random.Random(42)).repair(ctx).is_correct_fix
         for _ in range(5)]
    assert a == b
