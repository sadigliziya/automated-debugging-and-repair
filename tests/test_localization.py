"""Tests for the Assignment 2 fault-localization subsystem.

Covers the SBFL metric formulas (including the two extensions), the mutant
selection strategies, the hybrid combiner, ground-truth ranking, and the FauxPy
adapter's simulated mode + error handling.
"""

from __future__ import annotations

import json
import math
import random
import sqlite3

import pytest

from apr_framework.cli import main
from apr_framework.interfaces.fault_localization import FaultLocation
from apr_framework.localization import get_localizer
from apr_framework.localization.base import LocalizationError
from apr_framework.localization.hybrid import combine_hybrid, normalize_scores
from apr_framework.localization.models import LocalizationMode, LocalizationRequest
from apr_framework.localization.mutation_strategies import (
    Mutant,
    RandomBudgetStrategy,
    get_mutation_strategy,
)
from apr_framework.localization.ranking import (
    accuracy_at_k,
    rank_of_faulty_line,
)
from apr_framework.localization import metrics


# ---------------------------------------------------------------------------
# SBFL metrics
# ---------------------------------------------------------------------------

def test_registry_contains_extensions_and_builtins():
    names = metrics.available_metrics()
    assert {"tarantula", "ochiai", "dstar", "jaccard"} <= set(names)
    assert {"kulczynski2", "custom"} <= set(names)
    assert metrics.is_extension_metric("kulczynski2")
    assert metrics.is_extension_metric("custom")
    assert not metrics.is_extension_metric("ochiai")


def test_safe_division_never_raises_on_zero_spectrum():
    # A statement executed by no test at all must score 0, not crash.
    for name in metrics.available_metrics():
        assert metrics.score(name, 0, 0, 0, 0) == 0.0


def test_ochiai_known_value():
    # ef=2, ep=1, nf=0, np=... -> 2 / sqrt((2+0)*(2+1)) = 2/sqrt(6).
    assert metrics.ochiai(2, 1, 0, 5) == pytest.approx(2 / math.sqrt(6))


def test_kulczynski2_formula():
    ef, ep, nf, np = 3, 2, 1, 4
    expected = 0.5 * (ef / (ef + nf) + ef / (ef + ep))
    assert metrics.kulczynski2(ef, ep, nf, np) == pytest.approx(expected)


def test_custom_formula_and_properties():
    ef, ep, nf, np = 4, 3, 1, 2
    expected = (ef ** 2) / ((ef + ep + 1) * (ef + nf + 1))
    assert metrics.custom(ef, ep, nf, np) == pytest.approx(expected)
    # More passing coverage (larger ep) must not increase suspiciousness.
    assert metrics.custom(4, 10, 1, 2) < metrics.custom(4, 0, 1, 2)
    # More failing coverage (larger ef) must increase suspiciousness.
    assert metrics.custom(6, 3, 1, 2) > metrics.custom(2, 3, 1, 2)


def test_get_metric_unknown_raises():
    with pytest.raises(KeyError):
        metrics.get_metric("does-not-exist")


# ---------------------------------------------------------------------------
# Mutation strategies
# ---------------------------------------------------------------------------

def _mutants(n):
    return [Mutant(f"m{i}", "f.py", i, "AOR") for i in range(n)]


def test_random_budget_respects_budget_and_is_reproducible():
    mutants = _mutants(50)
    strat = RandomBudgetStrategy()
    a = strat.select(mutants, 10, random.Random(42))
    b = strat.select(mutants, 10, random.Random(42))
    assert len(a) == 10
    assert [m.mutant_id for m in a] == [m.mutant_id for m in b]  # deterministic


def test_random_budget_keeps_all_when_budget_exceeds_pool():
    mutants = _mutants(5)
    assert len(RandomBudgetStrategy().select(mutants, 100, random.Random(1))) == 5


def test_all_strategy_keeps_everything():
    mutants = _mutants(7)
    assert len(get_mutation_strategy("all").select(mutants, 3, random.Random(1))) == 7


def test_unknown_strategy_raises():
    with pytest.raises(KeyError):
        get_mutation_strategy("nope")


# ---------------------------------------------------------------------------
# Hybrid combination
# ---------------------------------------------------------------------------

def test_normalize_scores_min_max():
    locs = [
        FaultLocation("a.py", 1, 10.0),
        FaultLocation("a.py", 2, 0.0),
        FaultLocation("a.py", 3, 5.0),
    ]
    norm = normalize_scores(locs)
    assert norm[("a.py", 1)] == 1.0
    assert norm[("a.py", 2)] == 0.0
    assert norm[("a.py", 3)] == 0.5


def test_hybrid_alpha_extremes_recover_each_technique():
    sbfl = [FaultLocation("a.py", 1, 9.0), FaultLocation("a.py", 2, 1.0)]
    mbfl = [FaultLocation("a.py", 1, 0.0), FaultLocation("a.py", 2, 8.0)]
    # alpha=1 -> pure SBFL: line 1 wins.
    assert combine_hybrid(sbfl, mbfl, 1.0)[0].line == 1
    # alpha=0 -> pure MBFL: line 2 wins.
    assert combine_hybrid(sbfl, mbfl, 0.0)[0].line == 2


def test_single_nonzero_location_retains_signal_when_normalized():
    location = FaultLocation("module.py", 7, 0.8, technique="mbfl")
    assert normalize_scores([location])[("module.py", 7)] == 1.0


# ---------------------------------------------------------------------------
# Ranking / accuracy
# ---------------------------------------------------------------------------

def test_rank_of_faulty_line_matches_by_suffix():
    locs = [
        FaultLocation("pkg/other.py", 3, 0.9),
        FaultLocation("pkg/mod.py", 40, 0.8),
    ]
    gt = [{"file": "mod.py", "line": 40}]
    assert rank_of_faulty_line(locs, gt) == 2


def test_rank_none_when_absent_and_accuracy():
    locs = [FaultLocation("a.py", 1, 0.5)]
    assert rank_of_faulty_line(locs, [{"file": "a.py", "line": 99}]) is None
    assert accuracy_at_k([1, 3, None], 1) == pytest.approx(1 / 3)
    assert accuracy_at_k([1, 3, None], 5) == pytest.approx(2 / 3)


# ---------------------------------------------------------------------------
# FauxPy adapter (simulated mode) + error handling
# ---------------------------------------------------------------------------

def test_simulated_sbfl_localizes_known_bug():
    loc = get_localizer("fauxpy")
    req = LocalizationRequest(
        project="cookiecutter", bug_id=3, mode=LocalizationMode.SBFL,
        metric="kulczynski2", simulated=True,
    )
    result = loc.localize(req)
    assert result.status.value == "success"
    assert result.execution_mode.value == "simulated"
    assert result.ranked_locations
    gt = [{"file": "cookiecutter/prompt.py", "line": 91}]
    assert rank_of_faulty_line(result.ranked_locations, gt) == 1


def test_simulated_mbfl_tracks_mutation_stats():
    loc = get_localizer("fauxpy")
    req = LocalizationRequest(
        project="PySnooper", bug_id=3, mode=LocalizationMode.MBFL,
        mbfl_technique="metallaxis", mutation_strategy="random", budget=40,
        simulated=True,
    )
    result = loc.localize(req)
    ms = result.mutation_stats
    assert ms is not None
    assert ms.generated_mutants > 0
    assert ms.selected_mutants == 40
    assert ms.evaluated_mutants == ms.selected_mutants
    assert ms.total_time_seconds >= 0.0


def test_simulated_hybrid_runs_and_reports_alpha():
    loc = get_localizer("fauxpy")
    req = LocalizationRequest(
        project="thefuck", bug_id=25, mode=LocalizationMode.HYBRID,
        metric="ochiai", simulated=True, alpha=0.5,
    )
    result = loc.localize(req)
    assert result.mode is LocalizationMode.HYBRID
    assert result.metadata["alpha"] == 0.5
    assert result.ranked_locations[0].technique == "hybrid"


def test_real_mode_without_fauxpy_raises_clear_error():
    loc = get_localizer("fauxpy")
    req = LocalizationRequest(project="pandas", bug_id=12, simulated=False)
    with pytest.raises(LocalizationError) as exc:
        loc.localize(req)
    assert "not available" in str(exc.value).lower()


def test_unknown_metric_raises_before_running():
    loc = get_localizer("fauxpy")
    req = LocalizationRequest(
        project="cookiecutter", bug_id=3, metric="bogus", simulated=True
    )
    with pytest.raises(KeyError):
        loc.localize(req)


def test_extension_metric_scores_real_fauxpy_spectrum(tmp_path):
    from apr_framework.localization.fauxpy_adapter import FauxPyLocalizer

    project = tmp_path / "project"
    report = tmp_path / "report"
    project.mkdir()
    report.mkdir()
    database = report / "fauxpy.db"
    with sqlite3.connect(database) as connection:
        connection.execute(
            "CREATE TABLE Score "
            "(Entity TEXT, Ef REAL, Ep REAL, Nf REAL, Np REAL)"
        )
        connection.executemany(
            "INSERT INTO Score VALUES (?, ?, ?, ?, ?)",
            [
                (f"{project / 'module.py'}::10", 2, 0, 0, 3),
                (f"{project / 'module.py'}::20", 1, 2, 1, 1),
            ],
        )
    spectrum = FauxPyLocalizer._load_real_spectrum(report, project)
    ranked = spectrum.score("kulczynski2")
    assert ranked[0].file == "module.py"
    assert ranked[0].line == 10
    assert ranked[0].metadata == {"ef": 2, "ep": 0, "nf": 0, "np": 3}


def test_report_parser_requires_exact_requested_technique(tmp_path):
    from apr_framework.localization.fauxpy_adapter import FauxPyLocalizer

    (tmp_path / "Scores_Ochiai.csv").write_text(
        "Entity,Score\nmodule.py::10,1.0\n", encoding="utf-8"
    )
    request = LocalizationRequest(
        project="p", bug_id=1, mode=LocalizationMode.MBFL,
        mbfl_technique="metallaxis",
    )
    with pytest.raises(LocalizationError, match="Exact requested"):
        FauxPyLocalizer()._parse_report(tmp_path, request, tmp_path)


def test_relevant_pytest_args_come_from_benchmark_command(tmp_path):
    from apr_framework.localization.fauxpy_adapter import FauxPyLocalizer

    (tmp_path / "bugsinpy_run_test.sh").write_text(
        "pytest -q tests/test_bug.py::test_case\n", encoding="utf-8"
    )
    assert FauxPyLocalizer._relevant_pytest_args(tmp_path) == [
        "-q", "tests/test_bug.py::test_case"
    ]


# ---------------------------------------------------------------------------
# CLI integration
# ---------------------------------------------------------------------------

def test_cli_localize_simulated(tmp_path, capsys):
    code = main([
        "localize", "--project", "cookiecutter", "--bug", "3",
        "--metric", "custom", "--simulated",
        "--output-dir", str(tmp_path / "loc"),
    ])
    assert code == 0
    out = capsys.readouterr().out
    assert "Mode:      sbfl" in out
    assert "Faulty-line rank:" in out


def test_cli_localize_real_mode_errors(capsys, tmp_path):
    code = main([
        "localize", "--project", "pandas", "--bug", "12",
        "--output-dir", str(tmp_path / "loc"),
    ])
    assert code == 2
    assert "not available" in capsys.readouterr().err.lower()


def test_cli_evaluate_localization_writes_artifacts(tmp_path):
    config = {
        "backend": "fauxpy", "simulated": True, "seed": 42, "budget": 50,
        "output_dir": str(tmp_path / "assignment02"),
        "bugs": [{"project": "cookiecutter", "bug_id": 3},
                 {"project": "thefuck", "bug_id": 25}],
        "techniques": [
            {"name": "SBFL Ochiai", "mode": "sbfl", "metric": "ochiai"},
            {"name": "Hybrid", "mode": "hybrid", "metric": "kulczynski2"},
        ],
    }
    config_path = tmp_path / "eval.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")

    assert main(["evaluate-localization", "--config", str(config_path)]) == 0
    run_dirs = list((tmp_path / "assignment02").glob("run_*"))
    assert len(run_dirs) == 1
    for name in ("config.json", "results.json", "comparison_summary.json",
                 "README.md", "execution.log"):
        assert (run_dirs[0] / name).is_file()
    summary = json.loads((run_dirs[0] / "comparison_summary.json").read_text())
    assert len(summary["techniques"]) == 2
