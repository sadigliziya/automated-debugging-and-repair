"""Tests for template-based repair (Assignment 3)."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

from apr_framework.benchmarks.bugsinpy import catalog
from apr_framework.interfaces.fault_localization import FaultLocation
from apr_framework.interfaces.repair import RepairContext
from apr_framework.models import (
    BugInfo,
    ExecutionMode,
    TestResult as StructuredTestResult,
)
from apr_framework.repair import fl, ranking, templates, validator
from apr_framework.repair.models import CandidatePatch
from apr_framework.repair.real_validator import RealPatchValidator
from apr_framework.repair.template_repair import TemplateRepair
from apr_framework.repair.templates import (
    comparison_operator,
    none_check,
    off_by_one,
    params_of,
)


# -- Templates --------------------------------------------------------------

def test_comparison_operator_swaps_boundary():
    assert "0 <= i < n" in comparison_operator("0 <= i <= n")


def test_off_by_one_len_and_index():
    assert "x = len(a) - 1" in off_by_one("x = len(a)")
    assert "a[i - 1]" in off_by_one("a[i]")


def test_none_check_inserts_guard():
    lines = ["def f(items):", "    return len(items)"]
    variants = none_check(lines, 1, params_of(lines))
    bodies = ["\n".join(v[0]) for v in variants]
    assert any("if items is None:" in b and "return 0" in b for b in bodies)


def test_params_of_reads_signature():
    assert params_of(["def g(a, b=3):", "    pass"]) == ["a", "b"]


# -- Validator --------------------------------------------------------------

def test_run_tests_pass_and_fail():
    src = "def f(x):\n    return x + 1\n"
    assert validator.run_tests(
        src, {"entry": "f", "tests": [{"args": [1], "expected": 2}]}) == (1, 1)
    assert validator.run_tests(
        src, {"entry": "f", "tests": [{"args": [1], "expected": 99}]}) == (0, 1)


def test_run_tests_survives_exception():
    src = "def f(x):\n    return len(x)\n"
    assert validator.run_tests(
        src, {"entry": "f", "tests": [{"args": [None], "expected": 0}]}) == (0, 1)


def test_run_tests_supports_checks_with_setup():
    """The reproduction style: a setup prelude plus assertion checks."""
    scenario = {
        "setup": "BASE = 10\n",
        "checks": ["assert f(1) == 11", "assert f(2) == 99"],
    }
    src = "def f(x):\n    return BASE + x\n"
    assert validator.run_tests(src, scenario) == (1, 2)


def test_run_tests_checks_report_zero_when_source_is_broken():
    scenario = {"setup": "", "checks": ["assert f(1) == 1"]}
    assert validator.run_tests("def f(:\n", scenario) == (0, 1)


def test_matches_ground_truth():
    truth = validator.make_diff(["a = 1"], ["a = 2"], "m.py")
    same = validator.make_diff(["a = 1"], ["a = 2"], "m.py")
    other = validator.make_diff(["a = 1"], ["a = 3"], "m.py")
    assert validator.matches_ground_truth(same, truth)
    assert not validator.matches_ground_truth(other, truth)


# -- FL providers -----------------------------------------------------------

def test_perfect_locations_uses_ground_truth_line():
    sc = catalog.repair_scenario("cookiecutter", 3)
    locs = fl.perfect_locations(sc, "cookiecutter/prompt.py")
    assert len(locs) == 1 and locs[0].line == sc["fault_line"]


def test_auto_locations_rank_true_fault_first():
    sc = catalog.repair_scenario("cookiecutter", 3)
    locs = fl.auto_locations(sc, "cookiecutter/prompt.py",
                             total_failing=2, total_passing=4, seed=42)
    assert locs[0].line == sc["fault_line"]


# -- End-to-end repairer ----------------------------------------------------

def _context(project, bug_id, mode):
    sc = catalog.repair_scenario(project, bug_id)
    path = catalog.faulty_locations(project, bug_id)[0]["file"]
    if mode == "perfect":
        locs = fl.perfect_locations(sc, path)
    else:
        locs = fl.auto_locations(sc, path, total_failing=2, total_passing=4, seed=42)
    return RepairContext(bug=BugInfo(project=project, bug_id=bug_id),
                         workdir=Path("."), fault_locations=locs)


def test_repairs_all_three_bugs_perfect_fl():
    for project, bug_id in (("cookiecutter", 3), ("PySnooper", 3), ("thefuck", 25)):
        result = TemplateRepair().repair(_context(project, bug_id, "perfect"))
        assert result.is_correct_fix, f"{project}#{bug_id} not repaired"
        assert result.details["correct_count"] >= 1


def test_auto_fl_explores_more_candidates_than_perfect_fl():
    """Auto FL targets several suspicious lines, so it generates strictly more."""
    auto = TemplateRepair().repair(_context("cookiecutter", 3, "auto")).details
    perfect = TemplateRepair().repair(_context("cookiecutter", 3, "perfect")).details
    assert auto["candidates_total"] > perfect["candidates_total"]
    # Both still find the developer fix.
    assert auto["correct_count"] >= 1 and perfect["correct_count"] >= 1


def test_perfect_fl_repairs_with_a_single_plausible_patch():
    d = TemplateRepair().repair(_context("cookiecutter", 3, "perfect")).details
    assert d["plausible_count"] == d["correct_count"] == 1


def test_each_bug_is_fixed_by_its_expected_template():
    """The repair reproduces the real developer fix, not an incidental one."""
    expected = {
        ("cookiecutter", 3): "add_keyword_argument",
        ("PySnooper", 3): "identifier_substitution",
        ("thefuck", 25): "regex_anchor",
    }
    for (project, bug_id), template in expected.items():
        result = TemplateRepair().repair(_context(project, bug_id, "perfect"))
        correct = [p for p in result.details["patches"] if p["correct"]]
        assert correct, f"{project}#{bug_id} produced no correct patch"
        assert correct[0]["candidate"]["template"] == template


def test_ranking_moves_the_correct_patch_up_for_small_edits():
    """Task 4: the simplicity ranker should beat generation order here.

    thefuck#25's real fix is a two-character anchor swap, generated last; the
    edit-distance ranker should surface it far earlier.
    """
    d = TemplateRepair(ranker="simplicity").repair(
        _context("thefuck", 25, "perfect")).details
    assert d["first_correct_candidate_rank_ranked"] < d[
        "first_correct_candidate_rank_generation"]


def test_generation_ranker_is_a_faithful_baseline():
    d = TemplateRepair(ranker="generation").repair(
        _context("thefuck", 25, "perfect")).details
    assert d["first_correct_candidate_rank_ranked"] == d[
        "first_correct_candidate_rank_generation"]


def test_ranker_is_selectable():
    ctx = _context("cookiecutter", 3, "auto")
    for strategy in ranking.RANKERS:
        result = TemplateRepair(ranker=strategy).repair(ctx)
        assert result.details["ranker"] == strategy


def test_budget_caps_candidates():
    result = TemplateRepair(budget=2).repair(_context("cookiecutter", 3, "auto"))
    assert result.details["candidates_total"] <= 2


# -- Templates mined from real BugsInPy fixes -------------------------------

def test_add_keyword_argument_produces_the_cookiecutter_fix():
    line = "    x = click.prompt(prompt, type=click.Choice(c), default=default)"
    variants = templates.add_keyword_argument(line)
    assert any("show_choices=False)" in v for v in variants)


def test_add_keyword_argument_never_duplicates_an_existing_keyword():
    line = "    open(path, encoding='utf-8')"
    assert not any(v.count("encoding=") > 1 for v in templates.add_keyword_argument(line))


def test_add_keyword_argument_targets_a_continued_outer_call():
    lines = [
        "    user_choice = click.prompt(",
        "        prompt, type=click.Choice(choices), default=default",
        "    )",
    ]
    variants = templates.add_keyword_argument_multiline(lines, 1, [])
    assert any(
        new[1].endswith("default=default, show_choices=False")
        and new[2] == "    )"
        for new, _ in variants
    )


def test_identifier_substitution_produces_the_pysnooper_fix():
    lines = [
        "def get_write_function(output):",
        "    def write(s):",
        "        with open(output_path, 'a') as output_file:",
        "            output_file.write(s)",
    ]
    results = templates.identifier_substitution(lines, 2, ["output"])
    assert any("open(output, 'a')" in new[2] for new, _ in results)


def test_identifier_substitution_ignores_names_inside_string_literals():
    lines = ["def f(x):", "    return call('literal', x)"]
    results = templates.identifier_substitution(lines, 1, ["x"])
    assert not any("'x'" in new[1] for new, _ in results)


def test_regex_anchor_emits_an_escaped_word_boundary():
    line = r"    return re.sub('^mkdir (.*)', 'mkdir -p \\1', command.script)"
    variants = templates.regex_anchor(line)
    # The source text must contain a doubled backslash so Python parses it as
    # the regex word boundary and not as the backspace escape.
    assert any(r"'\\bmkdir" in v for v in variants)


# -- Ground truth fidelity --------------------------------------------------

def test_catalog_ground_truth_matches_real_bugsinpy_metadata():
    """Guards against the fabricated metadata this catalog previously held."""
    expected = {
        ("cookiecutter", 3): ("cookiecutter/prompt.py", 91,
                              "5c282f020a8db7e5e7c4e7b51b010556ca31fb7f"),
        ("PySnooper", 3): ("pysnooper/pysnooper.py", 26,
                           "6e3d797be3fa0a746fb5b1b7c7fea78eb926c208"),
        ("thefuck", 25): ("thefuck/rules/mkdir_p.py", 13,
                          "42a8b4f639269886e468762e6d100b6f01aad8ab"),
    }
    for (project, bug_id), (path, line, commit) in expected.items():
        locs = catalog.faulty_locations(project, bug_id)
        assert locs[0]["file"] == path
        assert locs[0]["line"] == line
        assert catalog.bug_details(project, bug_id)["buggy_commit"] == commit


def test_reproductions_are_red_before_and_green_after_the_developer_fix():
    for project, bug_id in (("cookiecutter", 3), ("PySnooper", 3), ("thefuck", 25)):
        sc = catalog.repair_scenario(project, bug_id)
        buggy_passed, total = validator.run_tests(sc["buggy_code"], sc)
        fixed_passed, _ = validator.run_tests(sc["fixed_code"], sc)
        assert buggy_passed < total, f"{project}#{bug_id} reproduction is not red"
        assert fixed_passed == total, f"{project}#{bug_id} fix does not go green"


# -- Real pipeline primitives ----------------------------------------------

def test_correctness_comparison_keeps_paths_and_hunk_locations():
    truth = validator.make_diff(["a", "bad"], ["a", "good"], "src/a.py")
    wrong_file = validator.make_diff(["a", "bad"], ["a", "good"], "src/b.py")
    wrong_line = validator.make_diff(["bad", "a"], ["good", "a"], "src/a.py")
    assert validator.matches_ground_truth(truth, truth)
    assert not validator.matches_ground_truth(wrong_file, truth)
    assert not validator.matches_ground_truth(wrong_line, truth)


def test_correctness_ignores_developer_regression_test_hunks():
    source = validator.make_diff(["bad"], ["good"], "src/module.py")
    added_test = validator.make_diff(["assert old"], ["assert new"], "tests/test_bug.py")
    assert validator.matches_ground_truth(source, source + added_test)


def test_perfect_locations_are_extracted_from_developer_diff():
    diff = validator.make_diff(
        ["def f(x):", "    return x <= 0"],
        ["def f(x):", "    return x < 0"],
        "src/module.py",
    )
    locations = validator.perfect_locations_from_diff(diff)
    assert locations[0]["file"] == "src/module.py"
    assert locations[0]["line"] == 2
    assert locations[0]["source"].startswith("git-diff")


def test_real_file_candidate_generation_writes_unified_diff(
    tmp_path, monkeypatch
):
    source = tmp_path / "src" / "module.py"
    source.parent.mkdir()
    original = ["def f(x):", "    return x <= 0"]
    fixed = ["def f(x):", "    return x < 0"]
    source.write_text("\n".join(original) + "\n", encoding="utf-8")
    truth = validator.make_diff(original, fixed, "src/module.py")

    def validate(self, candidate, patched_source, developer_diff):
        return True, validator.matches_ground_truth(candidate.diff, developer_diff), 2, 2, "", {
            "execution_mode": "real", "isolated": True
        }

    monkeypatch.setattr(RealPatchValidator, "validate", validate)
    context = RepairContext(
        bug=BugInfo("demo", 1), workdir=tmp_path,
        fault_locations=[
            FaultLocation("src/module.py", 2, 0.9, technique="sbfl:ochiai")
        ],
        oracle_patch=truth, benchmark=SimpleNamespace(),
        artifact_dir=tmp_path / "artifacts",
        localization_provenance={"execution_mode": "real", "report": "measured"},
    )
    result = TemplateRepair(
        templates=["comparison_operator"], budget=1
    ).repair(context)
    patch = result.details["patches"][0]
    assert patch["candidate"]["file"] == "src/module.py"
    assert "@@ -1,2 +1,2 @@" in patch["candidate"]["diff"]
    assert result.details["execution_mode"] == "real"
    assert result.details["localization_provenance"]["report"] == "measured"
    assert (tmp_path / "artifacts" / "candidate_diffs" / "candidate_0001.patch").is_file()


def test_real_validator_applies_patch_in_worktree_and_restores_base(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "module.py").write_text("value = 1\n", encoding="utf-8")
    (project / "bugsinpy_bug.info").write_text(
        'test_file=""\n', encoding="utf-8"
    )
    (project / "bugsinpy_run_test.sh").write_text(
        "pytest tests/test_demo.py\n", encoding="utf-8"
    )
    env_bin = project / "env" / "bin"
    env_site = project / "env" / "lib" / "python3.12" / "site-packages"
    env_bin.mkdir(parents=True)
    env_site.mkdir(parents=True)
    os.symlink(sys.executable, env_bin / "python")
    subprocess.run(["git", "init"], cwd=project, check=True, capture_output=True)
    subprocess.run(["git", "add", "module.py"], cwd=project, check=True)
    subprocess.run([
        "git", "-c", "user.name=Test", "-c", "user.email=test@example.com",
        "commit", "-m", "base",
    ], cwd=project, check=True, capture_output=True)

    class Shell:
        @staticmethod
        def project_environment(_path):
            return dict(os.environ)

    class Benchmark:
        timeout_seconds = 30
        _shell = Shell()

        @staticmethod
        def run_tests_in_project(project_name, bug_id, project_dir, all_tests=False):
            assert (Path(project_dir) / "module.py").read_text() == "value = 2\n"
            return StructuredTestResult(
                project_name, bug_id, 1, 1, 0, mode=ExecutionMode.REAL,
                returncode=0,
            )

    diff = validator.make_diff(["value = 1"], ["value = 2"], "module.py")
    candidate = CandidatePatch(1, "test", "module.py", 1, diff)
    isolated = tmp_path / "isolated"
    outcome = RealPatchValidator(
        Benchmark(), "demo", 1, project, isolated
    ).validate(candidate, "value = 2\n", diff)
    plausible, correct, _passed, _total, error, details = outcome
    assert plausible and correct and not error
    assert details["isolation_cleanup"]["returncode"] == 0
    assert not Path(details["candidate_worktree"]).exists()
    assert (project / "module.py").read_text() == "value = 1\n"
