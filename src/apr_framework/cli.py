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

All BugsInPy access goes through :class:`BugsInPyBenchmark`, so no raw
``bugsinpy-*`` commands are ever exposed to the user.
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

    return parser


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

    # No command given: show help.
    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
