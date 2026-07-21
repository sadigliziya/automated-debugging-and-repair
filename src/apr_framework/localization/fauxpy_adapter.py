"""FauxPy fault-localization adapter -- the ONLY FauxPy-aware module.

This adapter wraps `FauxPy <https://github.com/atom-sw/fauxpy>`_ behind the
framework's :class:`~apr_framework.localization.base.LocalizationBackend`
interface. Every FauxPy-specific detail -- how it is invoked (a pytest plugin),
its ``--family`` options, and its report/CSV output format -- lives here and
nowhere else, satisfying the requirement that "there is no direct call to FauxPy
from outside the adapter module".

Two execution modes, mirroring the Assignment 1 BugsInPy adapter:

* **Real mode** -- FauxPy is importable and a BugsInPy checkout is reachable.
  The adapter checks the bug out (via the existing BugsInPy adapter), runs FauxPy
  through pytest, and parses its score files. Real mode is used when the tools
  are present and the request did not force simulation.
* **Simulated mode** (``request.simulated=True``, or the CLI ``--simulated``
  flag) -- an *explicit, labelled* offline mode. The adapter synthesises a
  deterministic spectrum/mutant set from the offline catalog so the entire
  pipeline (all SBFL metrics incl. the Assignment 2 extensions, MBFL with mutant
  selection, and the hybrid technique) runs end-to-end and produces reproducible
  artifacts on any machine. This is never a *silent* fallback: if real mode is
  requested but the tools are missing, the adapter raises
  :class:`LocalizationError` with an actionable message.
"""

from __future__ import annotations

import importlib.util
import json
import math
import os
import random
import shlex
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..benchmarks.bugsinpy import catalog
from ..benchmarks.bugsinpy.adapter import BugsInPyBenchmark
from ..interfaces.fault_localization import FaultLocation
from ..models import ExecutionMode, Status
from . import hybrid, metrics
from .base import LocalizationBackend, LocalizationError, unavailable_message
from .models import (
    FaultLocalizationResult,
    LocalizationMode,
    LocalizationRequest,
    MutationStats,
)
from .mutation_strategies import Mutant, get_mutation_strategy
from .spectrum import Spectrum, simulate_spectrum
from .spectrum import StatementSpectrum

#: Maps our technique-family enum to FauxPy's ``--family`` option values.
_FAMILY_OPTION: Dict[LocalizationMode, str] = {
    LocalizationMode.SBFL: "sbfl",
    LocalizationMode.MBFL: "mbfl",
    LocalizationMode.PS: "ps",
    LocalizationMode.ST: "st",
}

#: MBFL techniques FauxPy already provides (selectable, but not our extension).
FAUXPY_MBFL_TECHNIQUES = ("metallaxis", "muse")

#: How many mutants the simulator fabricates per covered statement.
_MUTANTS_PER_STATEMENT = 3
_MUTATION_OPERATORS = ("AOR", "ROR", "LCR")


@dataclass
class _FauxPyRun:
    report_dir: Path
    command: List[str]
    returncode: int
    stdout: str
    stderr: str
    duration_seconds: float


class FauxPyLocalizer(LocalizationBackend):
    """Fault-localization backend backed by FauxPy (with an offline simulator)."""

    name = "fauxpy"

    def __init__(
        self,
        bugsinpy: Optional[BugsInPyBenchmark] = None,
        logger=None,
    ) -> None:
        """Args:
        bugsinpy: BugsInPy adapter used to check bugs out in real mode. Defaults
            to a fresh :class:`BugsInPyBenchmark`.
        logger: Optional logger for progress messages (used by the runner).
        """
        self._bugsinpy = bugsinpy or BugsInPyBenchmark()
        self._logger = logger

    # -- Availability -------------------------------------------------------

    @staticmethod
    def _fauxpy_installed() -> bool:
        """Return ``True`` if FauxPy is importable or on the PATH as a plugin."""
        if importlib.util.find_spec("fauxpy") is not None:
            return True
        return shutil.which("fauxpy") is not None

    def is_available(self) -> bool:
        """Real mode needs both FauxPy and a reachable BugsInPy install."""
        return self._fauxpy_installed() and self._bugsinpy.mode is ExecutionMode.REAL

    def _log(self, message: str) -> None:
        if self._logger is not None:
            self._logger.info(message)

    # -- Entry point --------------------------------------------------------

    def localize(self, request: LocalizationRequest) -> FaultLocalizationResult:
        """Run localization for ``request``; dispatch to real or simulated mode."""
        self._validate_request(request)

        if request.bugsinpy_home:
            self._bugsinpy = BugsInPyBenchmark(
                home=request.bugsinpy_home,
                timeout_seconds=request.timeout_seconds,
            )
        elif hasattr(self._bugsinpy, "timeout_seconds"):
            self._bugsinpy.timeout_seconds = request.timeout_seconds

        use_simulated = request.simulated or not self.is_available()
        if not request.simulated and not self.is_available():
            # Real mode was implicitly requested but the tools are missing.
            raise LocalizationError(unavailable_message(self.name))

        started = time.perf_counter()
        if use_simulated:
            self._log(
                f"Localizing {request.project}#{request.bug_id} in SIMULATED mode "
                f"(mode={request.mode.value}, metric={request.metric})"
            )
            result = self._localize_simulated(request)
        else:
            self._log(
                f"Localizing {request.project}#{request.bug_id} in REAL mode via "
                f"FauxPy (family={request.mode.value})"
            )
            result = self._localize_real(request)

        result.execution_time_seconds = time.perf_counter() - started
        if request.top_n is not None:
            result.ranked_locations = result.ranked_locations[: request.top_n]
        return result

    def _validate_request(self, request: LocalizationRequest) -> None:
        """Fail fast with clear errors for unknown metrics/techniques."""
        if request.backend != self.name:
            raise LocalizationError(
                f"FauxPyLocalizer received backend={request.backend!r}; "
                f"expected {self.name!r}."
            )
        if request.mode in (LocalizationMode.SBFL, LocalizationMode.HYBRID):
            metrics.get_metric(request.metric)  # raises KeyError -> clear message
        if request.mode in (LocalizationMode.MBFL, LocalizationMode.HYBRID):
            if request.mbfl_technique.lower() not in FAUXPY_MBFL_TECHNIQUES:
                raise LocalizationError(
                    f"Unknown MBFL technique {request.mbfl_technique!r}. "
                    f"Available: {list(FAUXPY_MBFL_TECHNIQUES)}"
                )
            get_mutation_strategy(request.mutation_strategy)  # validate

    # ======================================================================
    # REAL MODE (FauxPy invoked as a pytest plugin)
    # ======================================================================

    def _localize_real(
        self, request: LocalizationRequest
    ) -> FaultLocalizationResult:
        """Check out once, prepare, then run real FauxPy family session(s)."""
        base = Path(request.workdir).expanduser().resolve()
        base.mkdir(parents=True, exist_ok=True)
        workdir = base / (
            f"{request.project}_{request.bug_id}_"
            f"{uuid.uuid4().hex[:12]}"
        )
        checkout = self._bugsinpy.checkout(request.project, request.bug_id, workdir)
        if not checkout.success:
            raise LocalizationError(
                f"BugsInPy checkout failed for {request.project}#{request.bug_id}: "
                f"{checkout.message}\n{checkout.stderr[-2000:]}"
            )
        try:
            self._bugsinpy.prepare(request.project, request.bug_id, workdir)
        except Exception as exc:
            raise LocalizationError(str(exc)) from exc
        project_dir = Path(checkout.workdir)

        if request.mode is LocalizationMode.HYBRID:
            sbfl = self._localize_prepared(
                _clone(request, mode=LocalizationMode.SBFL), project_dir
            )
            mbfl = self._localize_prepared(
                _clone(request, mode=LocalizationMode.MBFL), project_dir
            )
            fused = hybrid.combine_hybrid(
                sbfl.ranked_locations, mbfl.ranked_locations, request.alpha
            )
            return FaultLocalizationResult(
                project=request.project, bug_id=request.bug_id,
                backend=self.name, mode=LocalizationMode.HYBRID,
                metric=request.metric, execution_mode=ExecutionMode.REAL,
                status=Status.SUCCESS, ranked_locations=fused,
                mutation_stats=mbfl.mutation_stats,
                metadata={
                    "alpha": request.alpha,
                    "inputs": [f"sbfl:{request.metric}",
                               f"mbfl:{request.mbfl_technique}"],
                    "workspace": str(workdir),
                    "sbfl": sbfl.metadata,
                    "mbfl": mbfl.metadata,
                },
            )

        result = self._localize_prepared(request, project_dir)
        result.metadata["workspace"] = str(workdir)
        return result

    def _localize_prepared(
        self, request: LocalizationRequest, project_dir: Path
    ) -> FaultLocalizationResult:
        run = self._run_fauxpy(request, project_dir)
        mutation_stats = None
        if request.mode is LocalizationMode.SBFL:
            spectrum = self._load_real_spectrum(run.report_dir, project_dir)
            locations = spectrum.score(request.metric)
            provenance = {
                "kind": "real-fauxpy-spectrum",
                "database": str(run.report_dir / "fauxpy.db"),
                "metric": request.metric,
                "formula_module": "apr_framework.localization.metrics",
                "tests": {
                    "failing": spectrum.total_failing,
                    "passing": spectrum.total_passing,
                },
            }
        else:
            locations = self._parse_report(run.report_dir, request, project_dir)
            provenance = {
                "kind": "real-fauxpy-scores",
                "technique": request.mbfl_technique
                if request.mode is LocalizationMode.MBFL else request.mode.value,
            }
            if request.mode is LocalizationMode.MBFL:
                mutation_stats = self._load_mutation_stats(
                    project_dir, request, run
                )

        if not locations:
            raise LocalizationError(
                f"FauxPy report {run.report_dir} contains no valid locations "
                f"for the requested {request.mode.value} technique."
            )
        return FaultLocalizationResult(
            project=request.project, bug_id=request.bug_id, backend=self.name,
            mode=request.mode, metric=request.metric if request.mode is
            LocalizationMode.SBFL else "", execution_mode=ExecutionMode.REAL,
            status=Status.SUCCESS,
            ranked_locations=locations,
            mutation_stats=mutation_stats,
            metadata={
                "report_dir": str(run.report_dir),
                "command": run.command,
                "returncode": run.returncode,
                "stdout": run.stdout,
                "stderr": run.stderr,
                "subprocess_seconds": run.duration_seconds,
                "provenance": provenance,
            },
        )

    def _run_fauxpy(
        self, request: LocalizationRequest, project_dir: Path
    ) -> _FauxPyRun:
        """Invoke FauxPy in the prepared environment and select only a new report."""
        family = _FAMILY_OPTION[request.mode]
        src_dir = self._infer_src_dir(request.project, project_dir)
        command = [
            sys.executable, "-m", "pytest",
            "--src", str(src_dir.relative_to(project_dir)),
            "--family", family,
            "--granularity", "statement",
        ]
        env = self._bugsinpy._shell.project_environment(project_dir)
        stats_path = project_dir / f".apr_mbfl_{uuid.uuid4().hex}.json"
        if request.mode is LocalizationMode.MBFL:
            command += ["-p", "apr_framework.localization.fauxpy_budget_plugin"]
            env.update({
                "APR_MBFL_STATS": str(stats_path),
                "APR_MBFL_STRATEGY": request.mutation_strategy,
                "APR_MBFL_BUDGET": str(request.budget),
                "APR_MBFL_SEED": str(request.seed),
            })
        if request.top_n is not None:
            command += ["--top-n", str(request.top_n)]
        command += self._relevant_pytest_args(project_dir)
        self._log("Running FauxPy: " + " ".join(command))
        report_parent = project_dir.parent
        before = set(report_parent.glob("FauxPyReport*"))
        started = time.perf_counter()
        try:
            completed = subprocess.run(
                command, cwd=str(project_dir), capture_output=True, text=True,
                check=False, timeout=request.timeout_seconds, env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise LocalizationError(
                f"FauxPy timed out after {request.timeout_seconds}s. "
                f"stdout:\n{exc.stdout or ''}\nstderr:\n{exc.stderr or ''}"
            ) from exc
        duration = time.perf_counter() - started
        if completed.returncode not in (0, 1):
            raise LocalizationError(
                f"FauxPy failed with exit code {completed.returncode}.\n"
                f"stdout:\n{completed.stdout[-4000:]}\n"
                f"stderr:\n{completed.stderr[-4000:]}"
            )
        created = set(report_parent.glob("FauxPyReport*")) - before
        if len(created) != 1:
            raise LocalizationError(
                f"FauxPy must create exactly one new report directory; found "
                f"{len(created)} in {report_parent}. Stale reports are never parsed."
            )
        report_dir = created.pop().resolve()
        config_file = report_dir / "Config.json"
        if not config_file.is_file():
            candidates = list(report_dir.glob("*.json"))
            config_file = next(
                (p for p in candidates if "config" in p.name.lower()), config_file
            )
        if not (report_dir / "fauxpy.db").is_file() or not config_file.is_file():
            raise LocalizationError(
                f"Malformed FauxPy report {report_dir}: database/config missing."
            )
        return _FauxPyRun(
            report_dir, command, completed.returncode, completed.stdout,
            completed.stderr, duration,
        )

    def _infer_src_dir(self, project: str, project_dir: Path) -> Path:
        """Best-effort guess of a project's source directory for ``--src``."""
        for candidate in (project, project.lower(), "src"):
            path = project_dir / candidate
            if path.is_dir():
                return path
        return project_dir

    @staticmethod
    def _relevant_pytest_args(project_dir: Path) -> List[str]:
        """Extract the benchmark's declared relevant pytest invocation."""
        run_file = project_dir / "bugsinpy_run_test.sh"
        if not run_file.is_file():
            raise LocalizationError(f"missing BugsInPy test command: {run_file}")
        for raw in run_file.read_text(encoding="utf-8-sig").splitlines():
            tokens = shlex.split(raw.strip()) if raw.strip() else []
            if "pytest" in tokens:
                return tokens[tokens.index("pytest") + 1:]
            if "py.test" in tokens:
                return tokens[tokens.index("py.test") + 1:]
            if tokens and Path(tokens[0]).name == "tox":
                if "--" in tokens:
                    return tokens[tokens.index("--") + 1:]
                return [
                    token for token in tokens[1:]
                    if not token.startswith("-") and token not in {"py", "py3"}
                ]
        raise LocalizationError(
            f"FauxPy requires a pytest command; none found in {run_file}."
        )

    @staticmethod
    def _load_real_spectrum(report_dir: Path, project_dir: Path) -> Spectrum:
        """Load FauxPy's real per-statement spectrum from its SQLite report."""
        database = report_dir / "fauxpy.db"
        try:
            with sqlite3.connect(str(database)) as connection:
                rows = connection.execute(
                    "SELECT Entity, Ef, Ep, Nf, Np FROM Score"
                ).fetchall()
        except (sqlite3.Error, OSError) as exc:
            raise LocalizationError(
                f"Cannot read real FauxPy spectrum from {database}: {exc}"
            ) from exc
        if not rows:
            raise LocalizationError(f"FauxPy spectrum is empty in {database}.")

        statements: List[StatementSpectrum] = []
        total_failing = total_passing = None
        for entity, ef, ep, nf, np in rows:
            parsed = _parse_entity(str(entity), project_dir)
            if parsed is None:
                raise LocalizationError(f"Malformed FauxPy spectrum entity: {entity!r}")
            file, line = parsed
            current_failing = int(ef + nf)
            current_passing = int(ep + np)
            if total_failing is None:
                total_failing, total_passing = current_failing, current_passing
            elif (total_failing, total_passing) != (
                current_failing, current_passing
            ):
                raise LocalizationError("Inconsistent test totals in FauxPy spectrum.")
            statements.append(
                StatementSpectrum(file=file, line=line, ef=int(ef), ep=int(ep))
            )
        if not total_failing:
            raise LocalizationError("FauxPy spectrum contains no failing tests.")
        return Spectrum(total_failing, int(total_passing or 0), statements)

    @staticmethod
    def _load_mutation_stats(
        project_dir: Path, request: LocalizationRequest, run: _FauxPyRun
    ) -> MutationStats:
        candidates = sorted(project_dir.glob(".apr_mbfl_*.json"))
        if len(candidates) != 1:
            raise LocalizationError(
                f"Expected one MBFL measurement file, found {len(candidates)}."
            )
        try:
            data = json.loads(candidates[0].read_text(encoding="utf-8"))
            required = {
                "generated_mutants", "selected_mutants", "evaluated_mutants",
                "generation_time_seconds", "validation_time_seconds",
            }
            missing = required - data.keys()
            if missing:
                raise ValueError(f"missing keys: {sorted(missing)}")
            return MutationStats(
                generated_mutants=int(data["generated_mutants"]),
                selected_mutants=int(data["selected_mutants"]),
                evaluated_mutants=int(data["evaluated_mutants"]),
                generation_time_seconds=float(data["generation_time_seconds"]),
                validation_time_seconds=float(data["validation_time_seconds"]),
                total_time_seconds=run.duration_seconds,
                strategy=request.mutation_strategy,
                budget=request.budget,
                technique=request.mbfl_technique,
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            raise LocalizationError(f"Malformed MBFL measurements: {exc}") from exc

    def _parse_report(
        self, report_dir: Path, request: LocalizationRequest, project_dir: Path
    ) -> List[FaultLocation]:
        """Parse FauxPy's CSV score files into ranked :class:`FaultLocation`\\ s.

        FauxPy writes one score file per technique with rows of the form
        ``<entity>,<score>`` where ``<entity>`` encodes ``path::line`` (statement
        granularity). We select the file matching the requested technique/metric.
        The parser is intentionally lenient about column/separator variants so it
        survives minor FauxPy version differences.
        """
        wanted = (
            request.metric
            if request.mode is LocalizationMode.SBFL
            else request.mbfl_technique
            if request.mode is LocalizationMode.MBFL
            else request.mode.value
        ).lower()

        score_files = list(report_dir.glob("Scores_*.csv"))
        chosen = next(
            (f for f in score_files
             if f.stem.lower() == f"scores_{wanted}"),
            None,
        )
        if chosen is None:
            raise LocalizationError(
                f"Exact requested score file Scores_{wanted}.csv is missing "
                f"from FauxPy report {report_dir}."
            )

        locations: List[FaultLocation] = []
        for line in chosen.read_text(encoding="utf-8").splitlines():
            parsed = _parse_score_row(line)
            if parsed is None:
                continue
            file, lineno, score = parsed
            file = _relative_file(file, project_dir)
            locations.append(
                FaultLocation(
                    file=file, line=lineno, score=score,
                    technique=f"{request.mode.value}:{wanted}",
                    metadata={"source": "fauxpy", "file": str(chosen.name)},
                )
            )
        locations.sort(key=lambda loc: (-loc.score, loc.file, loc.line))
        if not locations:
            raise LocalizationError(f"Malformed or empty score file: {chosen}")
        return locations

    # ======================================================================
    # SIMULATED MODE (deterministic, offline)
    # ======================================================================

    def _localize_simulated(
        self, request: LocalizationRequest
    ) -> FaultLocalizationResult:
        """Dispatch a simulated run by technique family."""
        faulty, num_failing, num_passing, has_gt = self._simulation_inputs(
            request.project, request.bug_id
        )
        base_seed = request.seed * 100003 + request.bug_id
        spectrum = simulate_spectrum(
            faulty_locations=faulty,
            total_failing=num_failing,
            total_passing=num_passing,
            seed=base_seed,
        )
        meta = {
            "ground_truth_available": has_gt,
            "faulty_locations": faulty,
            "num_failing": num_failing,
            "num_passing": num_passing,
        }

        if request.mode is LocalizationMode.SBFL:
            locations = spectrum.score(request.metric)
            return self._result(request, locations, LocalizationMode.SBFL,
                                 metric=request.metric, metadata=meta)

        if request.mode is LocalizationMode.MBFL:
            locations, stats = self._simulated_mbfl(
                request, spectrum, faulty, base_seed
            )
            return self._result(request, locations, LocalizationMode.MBFL,
                                 mutation_stats=stats,
                                 metadata={**meta, "mbfl_technique":
                                           request.mbfl_technique})

        if request.mode is LocalizationMode.HYBRID:
            sbfl_locations = spectrum.score(request.metric)
            mbfl_locations, stats = self._simulated_mbfl(
                request, spectrum, faulty, base_seed
            )
            fused = hybrid.combine_hybrid(
                sbfl_locations, mbfl_locations, request.alpha
            )
            return self._result(request, fused, LocalizationMode.HYBRID,
                                 metric=request.metric, mutation_stats=stats,
                                 metadata={**meta, "alpha": request.alpha,
                                           "mbfl_technique":
                                           request.mbfl_technique})

        # PS and ST: simulated approximations (documented as such).
        locations = self._simulated_trace_based(request, spectrum, faulty)
        return self._result(request, locations, request.mode, metadata=meta)

    def _simulation_inputs(
        self, project: str, bug_id: int
    ) -> Tuple[List[Dict[str, object]], int, int, bool]:
        """Gather (faulty_locations, num_failing, num_passing, has_ground_truth).

        Uses catalogued ground truth when present; otherwise synthesises a
        deterministic default location so the CLI still runs for any bug (the
        result is flagged ``ground_truth_available=False``).
        """
        details = catalog.bug_details(project, bug_id) or {}
        total = int(details.get("num_tests", 6))
        # FL-specific suite sizes (larger, more discriminative) take precedence
        # over the Assignment 1 pass/fail counts when the catalog provides them.
        num_failing = int(details.get("fl_failing_tests", details.get("num_failing", 1)))
        num_passing = int(
            details.get("fl_passing_tests", max(total - int(details.get("num_failing", 1)), 1))
        )
        faulty = details.get("faulty_locations")
        if faulty:
            return list(faulty), num_failing, num_passing, True
        default = [{"file": f"src/{project}/core.py", "line": 30 + (bug_id % 50)}]
        return default, num_failing, num_passing, False

    def _simulated_mbfl(
        self,
        request: LocalizationRequest,
        spectrum: Spectrum,
        faulty_locations: List[Dict[str, object]],
        base_seed: int,
    ) -> Tuple[List[FaultLocation], MutationStats]:
        """Simulate MBFL: generate mutants, apply selection, score by technique.

        The simulation is faithful to MBFL's *shape* -- mutants on the true fault
        tend to flip failing tests (a strong signal), while mutants elsewhere
        mostly flip passing tests -- so a smaller budget genuinely trades a bit
        of accuracy for speed, which is exactly what Task 3 asks us to observe.
        """
        rng = random.Random(base_seed + 7)
        faulty_keys = {
            (str(loc["file"]), int(loc["line"])) for loc in faulty_locations
        }
        total_failing = spectrum.total_failing
        total_passing = spectrum.total_passing
        # Per-statement failing coverage, so a mutant's chance of flipping a
        # failing test scales with how many failing tests execute the line.
        ef_map = {(s.file, s.line): s.ef for s in spectrum.statements}

        # --- Generation phase (mutants only on executed statements) ---------
        gen_start = time.perf_counter()
        mutants: List[Mutant] = []
        covered = [s for s in spectrum.statements if s.ef > 0]
        for stmt in covered:
            for i in range(_MUTANTS_PER_STATEMENT):
                mutants.append(
                    Mutant(
                        mutant_id=f"{stmt.file}:{stmt.line}:m{i}",
                        file=stmt.file, line=stmt.line,
                        operator=rng.choice(_MUTATION_OPERATORS),
                    )
                )
        generation_time = time.perf_counter() - gen_start

        # --- Selection phase (the cost-reduction strategy) ------------------
        strategy = get_mutation_strategy(request.mutation_strategy)
        selected = strategy.select(mutants, request.budget, rng)

        # --- Validation phase (simulate running tests on each mutant) -------
        # A mutant on the *true* fault reliably flips (nearly) all failing tests;
        # off-fault mutants only occasionally flip a failing test, scaled by the
        # statement's coincidental failing coverage. This gives MBFL its
        # characteristic precision, which the budget then trades away for speed.
        val_start = time.perf_counter()
        # statement -> list of (killed_by_failing, killed_by_passing)
        kills: Dict[Tuple[str, int], List[Tuple[int, int]]] = {}
        for mutant in selected:
            key = (mutant.file, mutant.line)
            if key in faulty_keys:
                killed_f = rng.randint(max(1, total_failing - 1), total_failing)
                killed_p = rng.randint(0, max(0, total_passing // 6))
            else:
                # Weak, coverage-scaled signal for off-fault mutants.
                ceiling = max(0, ef_map.get(key, 0) // 3)
                killed_f = rng.randint(0, ceiling) if ceiling else 0
                killed_p = rng.randint(0, total_passing)
            kills.setdefault(key, []).append((killed_f, killed_p))
        validation_time = time.perf_counter() - val_start

        locations = self._score_mbfl(
            kills, request.mbfl_technique, total_failing, total_passing
        )
        stats = MutationStats(
            generated_mutants=len(mutants),
            selected_mutants=len(selected),
            evaluated_mutants=len(selected),
            generation_time_seconds=generation_time,
            validation_time_seconds=validation_time,
            total_time_seconds=generation_time + validation_time,
            strategy=strategy.name,
            budget=request.budget,
            technique=request.mbfl_technique,
        )
        return locations, stats

    @staticmethod
    def _score_mbfl(
        kills: Dict[Tuple[str, int], List[Tuple[int, int]]],
        technique: str,
        total_failing: int,
        total_passing: int,
    ) -> List[FaultLocation]:
        """Turn per-statement mutant kill-info into a ranked list.

        * **Metallaxis**: a statement is as suspicious as its *most* suspicious
          mutant -- ``max`` of an Ochiai-style score over the statement's mutants.
        * **Muse**: uses the *average* balance between flipped failing and
          flipped passing tests over the statement's mutants.
        """
        technique = technique.lower()
        locations: List[FaultLocation] = []
        for (file, line), observations in kills.items():
            per_mutant = []
            for killed_f, killed_p in observations:
                if technique == "metallaxis":
                    denom = math.sqrt(total_failing * (killed_f + killed_p))
                    per_mutant.append(0.0 if denom == 0 else killed_f / denom)
                else:  # muse
                    f_ratio = killed_f / total_failing if total_failing else 0.0
                    p_ratio = killed_p / total_passing if total_passing else 0.0
                    per_mutant.append(max(0.0, f_ratio - p_ratio))
            if technique == "metallaxis":
                score = max(per_mutant) if per_mutant else 0.0
            else:
                score = sum(per_mutant) / len(per_mutant) if per_mutant else 0.0
            locations.append(
                FaultLocation(
                    file=file, line=line, score=score,
                    technique=f"mbfl:{technique}",
                    metadata={"mutants_evaluated": len(observations)},
                )
            )
        locations.sort(key=lambda loc: (-loc.score, loc.file, loc.line))
        return locations

    def _simulated_trace_based(
        self,
        request: LocalizationRequest,
        spectrum: Spectrum,
        faulty_locations: List[Dict[str, object]],
    ) -> List[FaultLocation]:
        """Simple PS/ST approximation used only in simulated mode.

        PS (predicate switching) and ST (stack-trace) are FauxPy families we
        expose for completeness. Offline we approximate them by ranking executed
        statements by failing-test coverage, nudging the catalogued fault upward
        (as a stack trace would). Clearly labelled ``approximation`` in metadata.
        """
        faulty_keys = {
            (str(loc["file"]), int(loc["line"])) for loc in faulty_locations
        }
        locations: List[FaultLocation] = []
        for stmt in spectrum.statements:
            base = stmt.ef / spectrum.total_failing if spectrum.total_failing else 0.0
            bonus = 0.5 if (stmt.file, stmt.line) in faulty_keys else 0.0
            locations.append(
                FaultLocation(
                    file=stmt.file, line=stmt.line, score=base + bonus,
                    technique=request.mode.value,
                    metadata={"approximation": True, "ef": stmt.ef},
                )
            )
        locations.sort(key=lambda loc: (-loc.score, loc.file, loc.line))
        return locations

    # -- Result helper ------------------------------------------------------

    def _result(
        self,
        request: LocalizationRequest,
        locations: List[FaultLocation],
        mode: LocalizationMode,
        metric: str = "",
        mutation_stats: Optional[MutationStats] = None,
        metadata: Optional[Dict[str, object]] = None,
    ) -> FaultLocalizationResult:
        return FaultLocalizationResult(
            project=request.project,
            bug_id=request.bug_id,
            backend=self.name,
            mode=mode,
            metric=metric,
            execution_mode=ExecutionMode.SIMULATED,
            status=Status.SUCCESS if locations else Status.FAILURE,
            ranked_locations=locations,
            mutation_stats=mutation_stats,
            metadata=metadata or {},
        )


# ---------------------------------------------------------------------------
# Module-level parsing helpers
# ---------------------------------------------------------------------------

def _relative_file(file: str, project_dir: Path) -> str:
    path = Path(file)
    if path.is_absolute():
        try:
            return path.resolve().relative_to(project_dir.resolve()).as_posix()
        except ValueError:
            return path.as_posix()
    return path.as_posix()


def _parse_entity(entity: str, project_dir: Path) -> Optional[Tuple[str, int]]:
    parts = entity.split("::")
    if len(parts) < 2:
        return None
    try:
        line = int(parts[-1])
    except ValueError:
        return None
    return _relative_file("::".join(parts[:-1]), project_dir), line

def _parse_score_row(row: str) -> Optional[Tuple[str, int, float]]:
    """Parse one FauxPy score row into ``(file, line, score)`` or ``None``.

    Accepts ``path::line,score`` and ``path::line::score`` style rows and skips
    headers/blank lines. Kept tolerant so the parser survives FauxPy version
    differences.
    """
    row = row.strip()
    if not row or row.lower().startswith(("entity", "name", "#")):
        return None
    # Split the trailing score off the row (last comma or whitespace field).
    for sep in (",", "\t"):
        if sep in row:
            entity, _, score_text = row.rpartition(sep)
            break
    else:
        entity, _, score_text = row.rpartition(" ")
    try:
        score = float(score_text.strip())
    except ValueError:
        return None
    # Entity looks like ``path::line`` or ``path::function::line``.
    parts = entity.split("::")
    file = parts[0].strip()
    lineno = 0
    for part in reversed(parts[1:]):
        if part.strip().isdigit():
            lineno = int(part.strip())
            break
    if not file or lineno == 0:
        return None
    return file, lineno, score


def _clone(request: LocalizationRequest, **overrides) -> LocalizationRequest:
    """Return a shallow copy of ``request`` with fields overridden."""
    from dataclasses import replace

    return replace(request, **overrides)
