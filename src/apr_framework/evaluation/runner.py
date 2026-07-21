"""The default evaluation runner.

The runner orchestrates the repair pipeline for every bug in an
:class:`~apr_framework.config.EvaluationConfig` and writes structured,
reproducible artifacts for each run:

.. code-block:: text

    runs/
      run_001/
        config.json      # exact configuration used for this run
        results.json     # structured, machine-readable results
        execution.log    # timestamped human-readable log

The per-bug pipeline is: **checkout -> test (before) -> repair -> test
(after)**. Because the repair component is a *dummy*, the post-repair test
result is derived from the repair outcome rather than by re-running a real suite:
applying the oracle fix turns the suite green; "no fix" leaves it red. This is
documented explicitly so the artifacts are never misleading, and the seam is
exactly where a real validator will plug in later.
"""

from __future__ import annotations

import json
import platform
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from ..benchmarks.registry import get_benchmark
from ..benchmarks.bugsinpy.adapter import BugsInPyBenchmark
from ..config import EvaluationConfig
from ..interfaces.benchmark import Benchmark
from ..interfaces.evaluation import EvaluationRunner
from ..interfaces.repair import RepairAlgorithm, RepairContext
from ..logging_utils import build_run_logger, close_logger
from ..models import (
    BugEvaluation,
    EvaluationSummary,
    ExecutionMode,
    RepairResult,
    Status,
    TestResult,
)
from ..repair.dummy import DummyRepair
from ..reporting.markdown import MarkdownReportGenerator
from ..interfaces.report import ReportGenerator
from .. import __version__


def _utc_now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).isoformat()


def allocate_run_dir(runs_dir: Path) -> Path:
    """Create and return the next ``run_XXX`` directory under ``runs_dir``.

    Run ids are zero-padded, monotonically increasing integers so runs sort
    chronologically and never clobber earlier artifacts.
    """
    runs_dir.mkdir(parents=True, exist_ok=True)
    existing = [
        int(p.name.split("_")[1])
        for p in runs_dir.glob("run_*")
        if p.is_dir() and p.name.split("_")[-1].isdigit()
    ]
    next_index = (max(existing) + 1) if existing else 1
    run_dir = runs_dir / f"run_{next_index:03d}"
    run_dir.mkdir(parents=True, exist_ok=False)
    return run_dir


class DefaultEvaluationRunner(EvaluationRunner):
    """Runs the dummy repair pipeline and persists structured artifacts."""

    name = "default"

    def __init__(
        self,
        benchmark: Optional[Benchmark] = None,
        repairer: Optional[RepairAlgorithm] = None,
        reporter: Optional[ReportGenerator] = None,
    ) -> None:
        """Args:
        benchmark: Benchmark adapter to use. Defaults to a BugsInPy adapter
            resolved from the config at run time.
        repairer: Repair component to use. Defaults to :class:`DummyRepair`
            constructed from the config.
        reporter: Report generator for the per-run ``report.md``. Defaults to
            :class:`MarkdownReportGenerator`.
        """
        self._benchmark = benchmark
        self._repairer = repairer
        self._reporter = reporter or MarkdownReportGenerator()

    def run(self, config: EvaluationConfig) -> EvaluationSummary:
        """Execute the pipeline for every configured bug and write artifacts."""
        run_dir = allocate_run_dir(Path(config.runs_dir))
        run_id = run_dir.name
        log_file = run_dir / "execution.log"
        logger = build_run_logger(run_id, log_file)

        started_at = _utc_now_iso()
        rng = random.Random(config.seed)
        if self._benchmark is not None:
            benchmark = self._benchmark
        elif config.benchmark == "bugsinpy":
            benchmark = BugsInPyBenchmark(timeout_seconds=config.timeout_seconds)
        else:
            benchmark = get_benchmark(config.benchmark)
        repairer = self._repairer or DummyRepair(
            correct_probability=config.correct_probability, rng=rng
        )

        # Persist the exact configuration up front so a crashed run still has it.
        self._write_config(run_dir, config, benchmark)

        logger.info("Starting evaluation run %s", run_id)
        logger.info("Framework version: %s", __version__)
        logger.info("Benchmark: %s", config.benchmark)
        if isinstance(benchmark, BugsInPyBenchmark):
            logger.info("Benchmark mode: %s", benchmark.mode.value)
        logger.info("Repair strategy: %s", repairer.name)
        logger.info("RNG seed: %s", config.seed)
        logger.info("Bugs to evaluate: %d", len(config.bugs))

        evaluations = []
        for selection in config.bugs:
            evaluation = self._evaluate_bug(
                benchmark, repairer, selection.project,
                selection.bug_id, Path(config.workdir), logger,
            )
            evaluations.append(evaluation)

        finished_at = _utc_now_iso()
        run_status = (
            Status.SUCCESS
            if all(e.status is not Status.ERROR for e in evaluations)
            else Status.ERROR
        )
        summary = EvaluationSummary(
            run_id=run_id,
            benchmark=config.benchmark,
            started_at=started_at,
            finished_at=finished_at,
            status=run_status,
            evaluations=evaluations,
        )

        self._write_results(run_dir, summary)
        self._reporter.generate(summary, run_dir / "report.md")
        logger.info(
            "Run %s finished: %d/%d bugs fixed (status=%s)",
            run_id, summary.fixed, summary.total, run_status.value,
        )
        close_logger(logger)
        return summary

    # -- Pipeline -----------------------------------------------------------

    def _evaluate_bug(
        self,
        benchmark: Benchmark,
        repairer: RepairAlgorithm,
        project: str,
        bug_id: int,
        workdir: Path,
        logger,
    ) -> BugEvaluation:
        """Run checkout -> test -> repair -> re-test for a single bug."""
        logger.info("-" * 60)
        logger.info("Evaluating %s bug #%s", project, bug_id)
        try:
            bug = benchmark.get_bug(project, bug_id)
            logger.info("Bug: %s", bug.description or "(no description)")

            checkout = benchmark.checkout(project, bug_id, workdir)
            logger.info(
                "Checkout: %s (%s) -> %s",
                "success" if checkout.success else "failure",
                checkout.mode.value, checkout.workdir,
            )
            if not checkout.success:
                return self._error_evaluation(
                    project, bug_id, checkout, "checkout failed"
                )

            benchmark.prepare(project, bug_id, workdir)

            test_before = benchmark.run_tests(project, bug_id, workdir)
            logger.info("Tests (before repair): %s", test_before.summary())
            if not test_before.valid:
                return self._error_evaluation(
                    project, bug_id, checkout,
                    test_before.execution_error or "invalid test execution",
                )

            oracle = getattr(benchmark, "oracle_patch", lambda *_: None)(
                project, bug_id
            )
            context = RepairContext(
                bug=bug,
                workdir=Path(checkout.workdir),
                test_result=test_before,
                oracle_patch=oracle,
            )
            repair = repairer.repair(context)
            logger.info("Repair: %s", repair.summary)

            test_after = self._tests_after_repair(test_before, repair)
            logger.info("Tests (after repair): %s", test_after.summary())

            fixed = repair.is_correct_fix and test_after.success
            logger.info("Bug %s#%s fixed: %s", project, bug_id, fixed)

            return BugEvaluation(
                project=project,
                bug_id=bug_id,
                status=Status.SUCCESS if fixed else Status.FAILURE,
                checkout=checkout,
                test_before=test_before,
                repair=repair,
                test_after=test_after,
                fixed=fixed,
            )
        except Exception as exc:  # noqa: BLE001 - runner must not crash mid-run
            logger.exception("Error while evaluating %s#%s", project, bug_id)
            return self._error_evaluation(project, bug_id, None, str(exc))

    def _tests_after_repair(
        self, test_before: TestResult, repair: RepairResult
    ) -> TestResult:
        """Derive the post-repair test result from the (dummy) repair outcome.

        If the oracle fix was applied the suite becomes green; otherwise it is
        unchanged from the pre-repair (red) result. A real patch validator will
        replace this with an actual re-run of the suite.
        """
        if repair.is_correct_fix:
            return TestResult(
                project=test_before.project,
                bug_id=test_before.bug_id,
                total=test_before.total,
                passed=test_before.total,
                failed=0,
                failing_tests=[],
                mode=test_before.mode,
                raw_output="post-repair suite green (oracle patch applied)",
            )
        return TestResult(
            project=test_before.project,
            bug_id=test_before.bug_id,
            total=test_before.total,
            passed=test_before.passed,
            failed=test_before.failed,
            failing_tests=list(test_before.failing_tests),
            mode=test_before.mode,
            raw_output="post-repair suite unchanged (no fix applied)",
        )

    def _error_evaluation(
        self, project, bug_id, checkout, message
    ) -> BugEvaluation:
        """Build a BugEvaluation representing an errored bug."""
        from ..models import CheckoutResult

        checkout = checkout or CheckoutResult(
            project=project, bug_id=bug_id, success=False,
            workdir="", mode=ExecutionMode.SIMULATED, message=message,
        )
        empty_tests = TestResult(
            project=project, bug_id=bug_id, total=0, passed=0, failed=0,
        )
        return BugEvaluation(
            project=project,
            bug_id=bug_id,
            status=Status.ERROR,
            checkout=checkout,
            test_before=empty_tests,
            repair=RepairResult(
                strategy="dummy", applied=False, is_correct_fix=False,
                summary=f"not attempted: {message}",
            ),
            test_after=None,
            fixed=False,
            error=message,
        )

    # -- Artifact writing ---------------------------------------------------

    def _write_config(
        self, run_dir: Path, config: EvaluationConfig, benchmark: Benchmark
    ) -> None:
        """Write ``config.json`` capturing exactly how this run was configured."""
        payload = {
            "run_id": run_dir.name,
            "framework_version": __version__,
            "created_at": _utc_now_iso(),
            "environment": {
                "python": platform.python_version(),
                "platform": platform.platform(),
            },
            "benchmark_mode": (
                benchmark.mode.value
                if isinstance(benchmark, BugsInPyBenchmark)
                else "n/a"
            ),
            "config": config.to_dict(),
        }
        (run_dir / "config.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )

    def _write_results(self, run_dir: Path, summary: EvaluationSummary) -> None:
        """Write ``results.json`` with the full structured run outcome."""
        (run_dir / "results.json").write_text(
            json.dumps(summary.to_dict(), indent=2), encoding="utf-8"
        )
