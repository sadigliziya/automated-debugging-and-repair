"""Command-line interface for the APR framework.

We use the standard-library :mod:`argparse` (rather than Typer/Click) so the CLI
works on any Python install with zero third-party dependencies -- valuable for
the in-person checkoff and for graders on a clean machine. The command surface
mirrors the assignment's examples::

    python -m apr_framework list-benchmarks
    python -m apr_framework bugsinpy list-projects
    python -m apr_framework bugsinpy list-bugs pandas
    python -m apr_framework bugsinpy checkout pandas 12
    python -m apr_framework bugsinpy test pandas 12
    python -m apr_framework evaluate --config config/evaluation.json

Assignment 2 adds automated fault localization (FauxPy backend)::

    python -m apr_framework localize --backend fauxpy --project pandas --bug 12
    python -m apr_framework localize --project cookiecutter --bug 3 --metric kulczynski2
    python -m apr_framework localize --project cookiecutter --bug 3 --mbfl \
        --mbfl-technique metallaxis --mutation-strategy random --budget 100
    python -m apr_framework localize --project cookiecutter --bug 3 --hybrid \
        --metric kulczynski2 --alpha 0.6
    python -m apr_framework evaluate-localization --config config/assignment02_eval.json

All BugsInPy access goes through :class:`BugsInPyBenchmark`, and all FauxPy
access through the localization adapter, so no raw ``bugsinpy-*`` or FauxPy
commands are ever exposed to the user.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__
from .benchmarks.registry import available_benchmarks, get_benchmark
from .benchmarks.bugsinpy.adapter import BugsInPyBenchmark
from .config import EvaluationConfig
from .evaluation.runner import DefaultEvaluationRunner

_DEFAULT_CONFIG = Path("config/evaluation.json")
_DEFAULT_WORKDIR = Path("workspace")
_DEFAULT_LOCALIZE_CONFIG = Path("config/assignment02_eval.json")
_DEFAULT_REPAIR_CONFIG = Path("config/assignment03_eval.json")
_DEFAULT_LLM_REPAIR_CONFIG = Path("config/assignment04_real_eval.json")
_DEFAULT_FULL_LLM_CONFIG = Path("config/assignment05_real_eval.json")


# --------------------------------------------------------------------------
# Parser construction
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    """Construct the top-level argument parser and its subcommands."""
    parser = argparse.ArgumentParser(
        prog="apr_framework",
        description="Automated Program Repair framework CLI.",
    )
    parser.add_argument(
        "--version", action="version", version=f"apr_framework {__version__}"
    )
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    sub.add_parser(
        "list-benchmarks", help="List the registered benchmark integrations."
    )

    # `bugsinpy` command group -------------------------------------------------
    bip = sub.add_parser(
        "bugsinpy", help="Interact with the BugsInPy benchmark."
    )
    bip.add_argument(
        "--home",
        type=Path,
        default=None,
        help="Path to a BugsInPy checkout (overrides $BUGSINPY_HOME).",
    )
    bip.add_argument(
        "--simulated",
        action="store_true",
        help="Force offline/simulated mode even if BugsInPy is installed.",
    )
    bip.add_argument(
        "--timeout",
        type=float,
        default=600.0,
        help="Timeout in seconds for each checkout/prepare/test command.",
    )
    bip_sub = bip.add_subparsers(dest="bugsinpy_command", metavar="<subcommand>")

    bip_sub.add_parser("list-projects", help="List available projects.")

    p_bugs = bip_sub.add_parser("list-bugs", help="List bugs for a project.")
    p_bugs.add_argument("project", help="Project name, e.g. pandas.")

    p_info = bip_sub.add_parser("info", help="Show metadata for a bug.")
    p_info.add_argument("project")
    p_info.add_argument("bug_id", type=int)

    p_checkout = bip_sub.add_parser("checkout", help="Check out a bug.")
    p_checkout.add_argument("project")
    p_checkout.add_argument("bug_id", type=int)
    p_checkout.add_argument("--workdir", type=Path, default=_DEFAULT_WORKDIR)

    p_test = bip_sub.add_parser("test", help="Run a bug's tests.")
    p_test.add_argument("project")
    p_test.add_argument("bug_id", type=int)
    p_test.add_argument("--workdir", type=Path, default=_DEFAULT_WORKDIR)

    # `evaluate` command -------------------------------------------------------
    p_eval = sub.add_parser(
        "evaluate", help="Run the dummy evaluation over the configured bugs."
    )
    p_eval.add_argument(
        "--config", type=Path, default=_DEFAULT_CONFIG,
        help=f"Path to the evaluation config (default: {_DEFAULT_CONFIG}).",
    )
    p_eval.add_argument(
        "--runs-dir", type=Path, default=None,
        help="Override the runs directory from the config.",
    )

    # `localize` command (Assignment 2) ---------------------------------------
    _add_localize_parser(sub)

    # `repair` / `evaluate-repair` commands (Assignment 3) --------------------
    _add_repair_parser(sub)

    p_evrep = sub.add_parser(
        "evaluate-repair",
        help="Run template repair over bugs x FL modes and write Task 5 artifacts.",
    )
    p_evrep.add_argument(
        "--config", type=Path, default=_DEFAULT_REPAIR_CONFIG,
        help=f"Repair evaluation config (default: {_DEFAULT_REPAIR_CONFIG}).",
    )

    p_evllm = sub.add_parser(
        "evaluate-llm-repair",
        help="Run the real Assignment 4 two-bug, twelve-cell LLM matrix.",
    )
    p_evllm.add_argument("--config", type=Path, default=_DEFAULT_LLM_REPAIR_CONFIG)
    p_evllm.add_argument("--output-dir", type=Path, default=None)
    p_evfull = sub.add_parser(
        "evaluate-full-llm",
        help="Run the real Assignment 5 two-bug fully LLM-driven pipeline.",
    )
    p_evfull.add_argument("--config", type=Path, default=_DEFAULT_FULL_LLM_CONFIG)
    p_evfull.add_argument("--output-dir", type=Path, default=None)
    p_evrep.add_argument(
        "--output-dir", type=Path, default=None,
        help="Override the output directory from the config.",
    )
    p_evrep.add_argument(
        "--fl-mode", choices=["auto", "perfect", "both"], default=None,
        help="Override the FL modes from the config.",
    )
    p_evrep.add_argument(
        "--ranker", choices=["simplicity", "fl_score", "generation"], default=None,
        help="Override the plausible-patch ranker from the config.",
    )

    # `evaluate-localization` command (Assignment 2) --------------------------
    p_evloc = sub.add_parser(
        "evaluate-localization",
        help="Compare FL techniques over several bugs and write Task 5 artifacts.",
    )
    p_evloc.add_argument(
        "--config", type=Path, default=_DEFAULT_LOCALIZE_CONFIG,
        help=f"FL evaluation config (default: {_DEFAULT_LOCALIZE_CONFIG}).",
    )
    p_evloc.add_argument(
        "--output-dir", type=Path, default=None,
        help="Override the output directory from the config.",
    )
    p_evloc.add_argument(
        "--real", action="store_true",
        help="Force real FauxPy mode (overrides 'simulated' in the config).",
    )

    return parser


def _add_localize_parser(sub) -> None:
    """Register the `localize` subcommand and all its options."""
    p = sub.add_parser(
        "localize",
        help="Run FauxPy or LLM fault localization for a real BugsInPy bug.",
    )
    p.add_argument("--backend", choices=["fauxpy", "llm"], default="fauxpy",
                   help="Localization backend (default: fauxpy).")
    p.add_argument("--project", required=True, help="BugsInPy project name.")
    p.add_argument("--bug", type=int, required=True, help="Bug id.")
    p.add_argument(
        "--mode", choices=["sbfl", "mbfl", "ps", "st", "hybrid"], default="sbfl",
        help="Technique family (default: sbfl). --mbfl/--hybrid are shortcuts.",
    )
    p.add_argument("--metric", default="ochiai",
                   help="SBFL metric: tarantula|ochiai|dstar|jaccard|"
                        "kulczynski2|custom (default: ochiai).")
    p.add_argument("--mbfl", action="store_true",
                   help="Shortcut for --mode mbfl.")
    p.add_argument("--mbfl-technique", default="metallaxis",
                   choices=["metallaxis", "muse"],
                   help="MBFL technique (default: metallaxis).")
    p.add_argument("--mutation-strategy", default="random",
                   help="Mutant-selection strategy: random|all (default: random).")
    p.add_argument("--budget", type=int, default=100,
                   help="Max mutants to evaluate (default: 100).")
    p.add_argument("--hybrid", action="store_true",
                   help="Shortcut for --mode hybrid.")
    p.add_argument("--alpha", type=float, default=0.6,
                   help="Hybrid weight on SBFL (MBFL gets 1-alpha; default 0.6).")
    p.add_argument("--seed", type=int, default=42,
                   help="RNG seed for reproducible selection/simulation.")
    p.add_argument("--top-n", type=int, default=None,
                   help="Truncate the ranked output to N locations.")
    p.add_argument("--simulated", action="store_true",
                   help="Use the deterministic offline spectrum (no FauxPy).")
    p.add_argument("--home", type=Path, default=None,
                   help="Path to the BugsInPy framework checkout.")
    p.add_argument("--workdir", type=Path, default=Path("workspace/localization"),
                   help="Parent directory for unique real bug checkouts.")
    p.add_argument("--timeout", type=float, default=600.0,
                   help="Timeout in seconds for preparation and FauxPy.")
    p.add_argument("--output-dir", type=Path, default=Path("runs/localization"),
                   help="Where to write the run directory "
                        "(default: runs/localization).")
    p.add_argument("--show", type=int, default=10,
                   help="How many top locations to print (default: 10).")
    p.add_argument("--model", default=None,
                   help="LLM-FL model (default: $GPT_RUB_MODEL).")
    p.add_argument("--temperature", type=float, default=0.0,
                   help="LLM-FL temperature (default: 0).")
    p.add_argument("--query-budget", type=int, default=1,
                   help="LLM-FL query budget (exactly one is currently used).")
    p.add_argument("--max-output-tokens", type=int, default=1000,
                   help="LLM-FL response token limit.")
    p.add_argument("--context-limit", type=int, default=12000,
                   help="Total bounded LLM-FL evidence size.")


def _add_repair_parser(sub) -> None:
    """Register the shared traditional/LLM repair subcommand."""
    p = sub.add_parser(
        "repair",
        help="Run traditional or LLM-based repair for a single BugsInPy bug.",
    )
    p.add_argument("--project", required=True, help="BugsInPy project name.")
    p.add_argument("--bug", type=int, required=True, help="Bug id.")
    p.add_argument("--fl-mode", choices=["auto", "perfect"], default="auto",
                   help="Suspicious locations from our FL (auto) or ground "
                        "truth (perfect). Default: auto.")
    p.add_argument("--fl-backend", choices=["fauxpy", "llm"], default="fauxpy",
                   help="Automated FL backend (default: fauxpy).")
    p.add_argument("--technique", choices=["traditional", "llm"],
                   default="traditional",
                   help="Repair backend (default: traditional).")
    p.add_argument("--budget", type=int, default=50,
                   help="Max candidate patches to generate (default: 50).")
    p.add_argument("--max-lines", type=int, default=10,
                   help="Max FL-suspected lines to target (default: 10).")
    p.add_argument("--templates", default=None,
                   help="Comma-separated templates to enable "
                        "(default: all). Names: " + ",".join(_available_templates()))
    p.add_argument("--ranker", choices=["simplicity", "fl_score", "generation"],
                   default="simplicity",
                   help="Plausible-patch ranker (default: simplicity).")
    p.add_argument("--metric", default="ochiai",
                   help="SBFL metric for auto FL (default: ochiai).")
    p.add_argument("--seed", type=int, default=42,
                   help="RNG seed for reproducible localization/search.")
    p.add_argument("--show", type=int, default=5,
                   help="How many ranked patches to print (default: 5).")
    p.add_argument("--simulated", action="store_true",
                   help="Run the catalog demonstration instead of real repair.")
    p.add_argument("--home", type=Path, default=None,
                   help="Path to the BugsInPy framework checkout.")
    p.add_argument("--workdir", type=Path, default=Path("workspace/repair"),
                   help="Parent directory for real checked-out bugs.")
    p.add_argument("--output-dir", type=Path, default=Path("results/assignment03/real"),
                   help="Directory for structured repair run artifacts.")
    p.add_argument("--timeout", type=float, default=600.0,
                   help="Per-command timeout in seconds (default: 600).")
    # Assignment 4 LLM settings. They are harmless for the traditional backend.
    p.add_argument("--model", default=None,
                   help="LLM model (default: $GPT_RUB_MODEL).")
    p.add_argument("--temperature", type=float, default=0.0,
                   help="LLM sampling temperature (default: 0).")
    p.add_argument("--max-candidates", type=int, default=1,
                   help="Maximum LLM patch responses to request.")
    p.add_argument("--llm-timeout", type=float, default=60.0,
                   help="Timeout for one GPT@RUB request.")
    p.add_argument("--llm-retries", type=int, default=2,
                   help="Bounded retries for transient API failures.")
    p.add_argument("--query-budget", type=int, default=3,
                   help="Maximum real LLM requests including retries.")
    p.add_argument("--candidate-budget", type=int, default=3,
                   help="Maximum parsed candidates to validate.")
    p.add_argument("--max-output-tokens", type=int, default=1200,
                   help="Maximum completion tokens per request.")
    p.add_argument("--context", nargs="*", default=[],
                   choices=["failing-tests", "error-traceback"],
                   help="Independently toggle bounded prompt enrichments.")
    p.add_argument("--iterative", action="store_true",
                   help="Feed real validation failures back to the LLM.")
    p.add_argument("--max-iterations", type=int, default=3,
                   help="Maximum iterative repair turns.")
    p.add_argument("--feedback-limit", type=int, default=4000,
                   help="Maximum feedback characters per turn.")
    p.add_argument("--code-context-limit", type=int, default=8000)
    p.add_argument("--test-context-limit", type=int, default=6000)
    p.add_argument("--error-context-limit", type=int, default=6000)
    p.add_argument("--retrieval-budget", type=int, default=0,
                   help="Maximum A5 static retrieval steps (default: disabled).")
    p.add_argument("--retrieval-max-results", type=int, default=5)
    p.add_argument("--retrieval-result-limit", type=int, default=6000)
    p.add_argument("--assess", action="store_true",
                   help="LLM-assess and rerank every plausible patch.")
    p.add_argument("--assessment-query-budget", type=int, default=10)
    p.add_argument("--assessment-timeout", type=float, default=60.0)
    p.add_argument("--assessment-max-output-tokens", type=int, default=400)


def _available_templates() -> List[str]:
    from .repair.templates import available_templates
    return available_templates()


# --------------------------------------------------------------------------
# Command handlers (each returns a process exit code)
# --------------------------------------------------------------------------

def _make_benchmark(args: argparse.Namespace) -> BugsInPyBenchmark:
    """Instantiate the BugsInPy adapter honouring --home/--simulated flags."""
    return BugsInPyBenchmark(
        home=getattr(args, "home", None),
        force_simulated=getattr(args, "simulated", False),
        timeout_seconds=getattr(args, "timeout", 600.0),
    )


def _cmd_list_benchmarks() -> int:
    print("Available benchmarks:")
    for name in available_benchmarks():
        print(f"  - {name}")
    return 0


def _cmd_bugsinpy_list_projects(benchmark: BugsInPyBenchmark) -> int:
    projects = benchmark.list_projects()
    print(f"BugsInPy projects ({len(projects)}):")
    for project in projects:
        print(f"  - {project}")
    return 0


def _cmd_bugsinpy_list_bugs(benchmark: BugsInPyBenchmark, project: str) -> int:
    try:
        bugs = benchmark.list_bugs(project)
    except KeyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    ids = ", ".join(str(b) for b in bugs)
    print(f"{project}: {len(bugs)} bugs")
    print(f"  ids: {ids}")
    return 0


def _cmd_bugsinpy_info(
    benchmark: BugsInPyBenchmark, project: str, bug_id: int
) -> int:
    try:
        bug = benchmark.get_bug(project, bug_id)
    except KeyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"Project:        {bug.project}")
    print(f"Bug ID:         {bug.bug_id}")
    print(f"Python version: {bug.python_version or 'n/a'}")
    print(f"Buggy commit:   {bug.buggy_commit or 'n/a'}")
    print(f"Fixed commit:   {bug.fixed_commit or 'n/a'}")
    print(f"Test file:      {bug.test_file or 'n/a'}")
    print(f"Description:    {bug.description or 'n/a'}")
    return 0


def _cmd_bugsinpy_checkout(
    benchmark: BugsInPyBenchmark, project: str, bug_id: int, workdir: Path
) -> int:
    try:
        result = benchmark.checkout(project, bug_id, workdir)
    except KeyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"Project:  {project}")
    print(f"Bug ID:   {bug_id}")
    print(f"Checkout: {'success' if result.success else 'failure'}")
    print(f"Mode:     {result.mode.value}")
    print(f"Workdir:  {result.workdir}")
    print(f"Note:     {result.message}")
    return 0 if result.success else 1


def _cmd_bugsinpy_test(
    benchmark: BugsInPyBenchmark, project: str, bug_id: int, workdir: Path
) -> int:
    from .benchmarks.bugsinpy.adapter import BugsInPyExecutionError

    try:
        checkout = benchmark.checkout(project, bug_id, workdir)
        if not checkout.success:
            print(f"error: checkout failed: {checkout.message}", file=sys.stderr)
            return 1
        benchmark.prepare(project, bug_id, workdir)
        result = benchmark.run_tests(project, bug_id, workdir)
    except KeyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except BugsInPyExecutionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    # Output mirrors the assignment's Listing 1.
    print(f"Project: {project}")
    print(f"Bug ID: {bug_id}")
    print(f"Checkout: {'success' if checkout.success else 'failure'}")
    print(f"Mode: {result.mode.value}")
    print(f"Tests run: {result.total}")
    print(f"Failing: {result.failed}")
    print(f"Passing: {result.passed}")
    if result.errors:
        print(f"Errors: {result.errors}")
    if result.failing_tests:
        print("Failing tests:")
        for test in result.failing_tests:
            print(f"  - {test}")
    if not result.valid:
        print(f"error: {result.execution_error}", file=sys.stderr)
        if result.stderr:
            print(result.stderr.rstrip(), file=sys.stderr)
        return 1
    return 0


def _cmd_evaluate(config_path: Path, runs_dir: Optional[Path]) -> int:
    try:
        config = EvaluationConfig.load(config_path)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if runs_dir is not None:
        config.runs_dir = runs_dir

    runner = DefaultEvaluationRunner()
    summary = runner.run(config)

    print()
    print(f"Run:      {summary.run_id}")
    print(f"Status:   {summary.status.value}")
    print(f"Bugs:     {summary.total}")
    print(f"Fixed:    {summary.fixed}")
    print(f"Artifacts: {config.runs_dir / summary.run_id}")
    return 0 if summary.status.value != "error" else 1


# --------------------------------------------------------------------------
# Fault localization handlers (Assignment 2)
# --------------------------------------------------------------------------

def _cmd_localize(args: argparse.Namespace) -> int:
    """Build a LocalizationRequest from CLI args and run it."""
    from .localization.base import LocalizationError
    from .localization.models import LocalizationMode, LocalizationRequest
    from .evaluation.fault_localization_runner import LocalizationRunner

    # --hybrid / --mbfl are convenience shortcuts over --mode.
    mode = args.mode
    if args.hybrid:
        mode = "hybrid"
    elif args.mbfl:
        mode = "mbfl"

    request = LocalizationRequest(
        project=args.project, bug_id=args.bug, backend=args.backend,
        mode=LocalizationMode(mode), metric=args.metric,
        mbfl_technique=args.mbfl_technique,
        mutation_strategy=args.mutation_strategy, budget=args.budget,
        alpha=args.alpha, seed=args.seed, top_n=args.top_n,
        simulated=args.simulated,
        workdir=str(args.workdir.resolve()),
        bugsinpy_home=str(args.home.resolve()) if args.home else None,
        timeout_seconds=args.timeout,
        model=args.model or "", temperature=args.temperature,
        llm_query_budget=args.query_budget,
        llm_max_output_tokens=args.max_output_tokens,
        llm_context_limit=args.context_limit,
    )
    try:
        runner = LocalizationRunner(output_dir=args.output_dir)
        result = runner.run(request)
    except LocalizationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyError as exc:  # unknown metric surfaced from the registry
        print(f"error: {exc}", file=sys.stderr)
        return 2

    _print_localization_result(result, args.show)
    return 0 if result.status.value != "error" else 1


def _print_localization_result(result, show: int) -> None:
    """Pretty-print a localization result to the console."""
    print(f"Project:   {result.project}")
    print(f"Bug ID:    {result.bug_id}")
    print(f"Backend:   {result.backend}")
    print(f"Mode:      {result.mode.value}"
          + (f" (metric={result.metric})" if result.metric else ""))
    print(f"Execution: {result.execution_mode.value}")
    print(f"Status:    {result.status.value}")
    print(f"Time:      {result.execution_time_seconds:.4f}s")
    rank = result.metadata.get("faulty_line_rank")
    if "faulty_line_rank" in result.metadata:
        print(f"Faulty-line rank: {rank if rank is not None else 'not localized'}")
    if result.mutation_stats:
        ms = result.mutation_stats
        print(f"Mutants:   generated={ms.generated_mutants} "
              f"selected={ms.selected_mutants} evaluated={ms.evaluated_mutants} "
              f"(strategy={ms.strategy}, budget={ms.budget})")
        print(f"Mutant time: generation={ms.generation_time_seconds:.4f}s "
              f"validation={ms.validation_time_seconds:.4f}s")
    print(f"Top {min(show, len(result.ranked_locations))} suspicious locations:")
    for i, loc in enumerate(result.ranked_locations[:show], start=1):
        fn = f" ({loc.function})" if loc.function else ""
        print(f"  {i:2}. {loc.score:.4f}  {loc.file}:{loc.line}{fn}")


def _cmd_repair(args: argparse.Namespace) -> int:
    """Build FL locations, run the template repairer, print the report."""
    if args.simulated and args.technique == "llm":
        print("error: real LLM repair never supports simulated responses", file=sys.stderr)
        return 2
    if not args.simulated:
        from .repair.pipeline import RealRepairPipeline
        from .repair.llm_repair import LLMRepairOptions
        from .repair.llm_assessor import AssessmentOptions

        templates = args.templates.split(",") if args.templates else None
        llm_options = LLMRepairOptions(
            model=args.model or "", temperature=args.temperature,
            max_patch_candidates=args.max_candidates,
            request_timeout_seconds=args.llm_timeout,
            retries=args.llm_retries, query_budget=args.query_budget,
            candidate_budget=args.candidate_budget,
            max_output_tokens=args.max_output_tokens,
            iterative=args.iterative, max_iterations=args.max_iterations,
            feedback_limit=args.feedback_limit,
            code_context_limit=args.code_context_limit,
            test_context_limit=args.test_context_limit,
            error_context_limit=args.error_context_limit,
            context=args.context,
            retrieval_budget=args.retrieval_budget,
            retrieval_max_results=args.retrieval_max_results,
            retrieval_result_limit=args.retrieval_result_limit,
        )
        assessment_options = AssessmentOptions(
            model=args.model or "", temperature=args.temperature,
            request_timeout_seconds=args.assessment_timeout,
            max_output_tokens=args.assessment_max_output_tokens,
            query_budget=args.assessment_query_budget,
        )
        try:
            result, run_dir = RealRepairPipeline(
                bugsinpy_home=args.home, workdir=args.workdir,
                output_dir=args.output_dir, timeout_seconds=args.timeout,
            ).run(
                args.project, args.bug, fl_mode=args.fl_mode,
                metric=args.metric, seed=args.seed, templates=templates,
                budget=args.budget, max_lines=args.max_lines,
                ranker=args.ranker,
                technique=args.technique, llm_options=llm_options,
                fl_backend=args.fl_backend, assess=args.assess,
                assessment_options=assessment_options,
            )
        except (RuntimeError, ValueError, KeyError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        _print_repair_result(result, args.show)
        print(f"Artifacts: {run_dir}")
        return 0 if result.applied else 1

    from .benchmarks.bugsinpy import catalog
    from .interfaces.repair import RepairContext
    from .models import BugInfo
    from .repair import fl, validator
    from .repair.template_repair import TemplateRepair

    scenario = catalog.repair_scenario(args.project, args.bug)
    if not scenario:
        print(f"error: no repair scenario catalogued for "
              f"{args.project}#{args.bug}", file=sys.stderr)
        return 2

    locs = catalog.faulty_locations(args.project, args.bug) or [
        {"file": f"{args.project}.py"}]
    path = locs[0]["file"]
    passed, total = validator.run_tests(scenario["buggy_code"] + "\n", scenario)
    total_failing = max(1, total - passed)

    if args.fl_mode == "perfect":
        fault_locations = fl.perfect_locations(scenario, path)
    else:
        fault_locations = fl.auto_locations(
            scenario, path, total_failing=total_failing, total_passing=passed,
            seed=args.seed, metric=args.metric)

    templates = args.templates.split(",") if args.templates else None
    repairer = TemplateRepair(
        templates=templates, budget=args.budget, max_lines=args.max_lines,
        ranker=args.ranker)
    context = RepairContext(
        bug=BugInfo(project=args.project, bug_id=args.bug),
        workdir=Path("."), fault_locations=fault_locations)
    result = repairer.repair(context)
    _print_repair_result(result, args.show)
    return 0 if result.applied else 1


def _print_repair_result(result, show: int) -> None:
    report = result.details
    print(f"Project:   {report['project']}")
    print(f"Bug ID:    {report['bug_id']}")
    print(f"FL mode:   {report['fl_mode']} ({report['fl_technique']})")
    if result.strategy == "llm":
        print(f"LLM model: {report['llm']['model']}")
        print(f"Queries:   {report['llm']['query_count']}  "
              f"iterations: {report['iteration_count']}  "
              f"stop: {report['stop_reason']}")
        print(f"Retrieval steps: {report['llm'].get('retrieval_steps', 0)}")
        if "assessment" in report:
            print(f"Assessed plausible patches: {report['assessment']['plausible_patches']}  "
                  f"queries: {report['assessment']['query_count']}")
    else:
        print(f"Ranker:    {report['ranker']}")
    print(f"Suspicious lines: "
          f"{[s['line'] for s in report['suspicious_lines']]}")
    print(f"Candidates: {report['candidates_total']}  "
          f"plausible: {report['plausible_count']}  "
          f"correct: {report['correct_count']}")
    ttfp = report["time_to_first_plausible"]
    ttfp_text = f"{ttfp}s" if ttfp is not None else "n/a"
    print(f"Time to first plausible: {ttfp_text}  "
          f"total: {report['total_time_seconds']}s")
    gt = report.get("ground_truth_location")
    if gt:
        print(f"Ground truth: {gt['file']}:{gt['line']} (real BugsInPy location; "
              f"candidate lines below are relative to the reproduction)")
    if "first_correct_rank_generation" in report:
        print(f"First correct rank (plausible only): generation="
              f"{report['first_correct_rank_generation']} "
              f"ranked={report['first_correct_rank_ranked']}")
    ranked = [p for p in report["patches"] if p["plausible"]]
    ranked.sort(key=lambda p: (p["ranked_rank"] is None, p["ranked_rank"]))
    print(f"Top {min(show, len(ranked))} plausible patches (ranked):")
    for p in ranked[:show]:
        tag = "CORRECT" if p["correct"] else "plausible"
        c = p["candidate"]
        print(f"  #{p['ranked_rank']} [{tag}] {c['template']} "
              f"@ {c['file']}:{c['line']} ({c['changed_lines']} changed lines)")


def _cmd_evaluate_repair(
    config_path: Path, output_dir: Optional[Path],
    fl_mode: Optional[str], ranker: Optional[str],
) -> int:
    """Run the bugs x FL-modes repair matrix and print a short summary."""
    from .evaluation.repair_runner import RepairEvalConfig, RepairEvaluationRunner

    try:
        config = RepairEvalConfig.load(config_path)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if output_dir is not None:
        config.output_dir = output_dir
    if fl_mode is not None:
        config.fl_modes = ["auto", "perfect"] if fl_mode == "both" else [fl_mode]
    if ranker is not None:
        config.ranker = ranker

    aggregate = RepairEvaluationRunner().run(config)
    print()
    print("Template-repair evaluation complete")
    print(f"Bugs:      {', '.join(aggregate['bugs'])}")
    print(f"Ranker:    {aggregate['ranker']}")
    print(f"Artifacts: {aggregate['run_dir']}")
    for mode, m in aggregate["by_fl_mode"].items():
        print(f"  - {mode:7} "
              f"repaired(correct)={m['bugs_with_correct']}/{m['bugs']} "
              f"plausible={m['plausible_total']} correct={m['correct_total']} "
              f"candidates={m['candidates_total']}")
    return 0


def _cmd_evaluate_localization(
    config_path: Path, output_dir: Optional[Path], real: bool
) -> int:
    """Run the bugs x techniques comparison and print a short summary."""
    from .evaluation.fault_localization_runner import (
        LocalizationEvalConfig,
        LocalizationEvaluationRunner,
    )

    try:
        config = LocalizationEvalConfig.load(config_path)
    except (FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if output_dir is not None:
        config.output_dir = output_dir
    if real:
        config.simulated = False

    summary = LocalizationEvaluationRunner().run(config)
    print()
    print(f"FL evaluation complete ({summary['execution_mode']} mode)")
    print(f"Bugs:       {', '.join(summary['bugs'])}")
    print(f"Artifacts:  {summary['run_dir']}")
    print("Top-1 accuracy by technique:")
    for tech in summary["techniques"]:
        print(f"  - {tech['name']:40} "
              f"top1={tech['accuracy']['top_1']} "
              f"best_rank={tech['best_rank']}")
    return 0


def _cmd_evaluate_llm_repair(config_path: Path, output_dir: Optional[Path]) -> int:
    from .evaluation.llm_repair_runner import (
        LLMRepairEvalConfig, LLMRepairEvaluationRunner,
    )
    try:
        config = LLMRepairEvalConfig.load(config_path)
        if output_dir is not None:
            config.output_dir = output_dir
        aggregate = LLMRepairEvaluationRunner().run(config)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Assignment 4 matrix complete: {aggregate['cells']} real cells")
    print(f"Artifacts: {aggregate['run_dir']}")
    return 0


def _cmd_evaluate_full_llm(config_path: Path, output_dir: Optional[Path]) -> int:
    from .evaluation.full_llm_runner import FullLLMEvalConfig, FullLLMEvaluationRunner

    try:
        config = FullLLMEvalConfig.load(config_path)
        if output_dir is not None:
            config.output_dir = output_dir
        aggregate = FullLLMEvaluationRunner().run(config)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"Assignment 5 full pipeline complete: {aggregate['runs']} real runs")
    print(f"Artifacts: {aggregate['run_dir']}")
    return 0


# --------------------------------------------------------------------------
# Dispatch
# --------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    """CLI entry point. Returns a process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "list-benchmarks":
        return _cmd_list_benchmarks()

    if args.command == "bugsinpy":
        benchmark = _make_benchmark(args)
        sub = args.bugsinpy_command
        if sub == "list-projects":
            return _cmd_bugsinpy_list_projects(benchmark)
        if sub == "list-bugs":
            return _cmd_bugsinpy_list_bugs(benchmark, args.project)
        if sub == "info":
            return _cmd_bugsinpy_info(benchmark, args.project, args.bug_id)
        if sub == "checkout":
            return _cmd_bugsinpy_checkout(
                benchmark, args.project, args.bug_id, args.workdir
            )
        if sub == "test":
            return _cmd_bugsinpy_test(
                benchmark, args.project, args.bug_id, args.workdir
            )
        # No subcommand given.
        parser.parse_args(["bugsinpy", "--help"])
        return 2

    if args.command == "evaluate":
        return _cmd_evaluate(args.config, args.runs_dir)

    if args.command == "localize":
        return _cmd_localize(args)

    if args.command == "evaluate-localization":
        return _cmd_evaluate_localization(
            args.config, args.output_dir, args.real
        )

    if args.command == "repair":
        return _cmd_repair(args)

    if args.command == "evaluate-repair":
        return _cmd_evaluate_repair(
            args.config, args.output_dir, args.fl_mode, args.ranker
        )

    if args.command == "evaluate-llm-repair":
        return _cmd_evaluate_llm_repair(args.config, args.output_dir)

    if args.command == "evaluate-full-llm":
        return _cmd_evaluate_full_llm(args.config, args.output_dir)

    # No command given: show help.
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
