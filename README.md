# APR Framework — Assignments 1–2

This snapshot extends the Assignment 1 BugsInPy framework with automated fault
localization. It integrates FauxPy, implements spectrum- and mutation-based
ranking, combines them in a hybrid technique, and records reproducible
localization evaluations. It deliberately contains no repair implementation.

## Included functionality

Assignment 1 provides the packaged framework, component interfaces, BugsInPy
adapter, CLI foundation, dummy repair, evaluation runner, structured artifacts,
and failure-aware subprocess handling.

Assignment 2 adds:

- FauxPy-backed real execution for SBFL, MBFL, predicate switching, and stack
  trace localization;
- Tarantula, Ochiai, DStar, Jaccard, Kulczynski2, and a documented custom SBFL
  metric;
- Metallaxis and MUSE MBFL scoring with explicit mutant-selection strategies
  and budgets;
- normalized hybrid SBFL/MBFL rankings with configurable `alpha`;
- per-run JSON/log artifacts plus comparison summaries and Top-k metrics;
- developer-diff ground truth for real BugsInPy evaluations.

## Installation and Ubuntu 24.04

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev,fauxpy]"
python -m pytest -q
```

```bash
docker build -t apr-assignment2 .
docker run --rm apr-assignment2 python -m pytest -q
```

## CLI examples

Assignment 1 commands remain available:

```bash
python -m apr_framework bugsinpy --simulated test PySnooper 3
python -m apr_framework evaluate --config config/evaluation.json
```

Localization examples:

```bash
python -m apr_framework localize --simulated \
  --project cookiecutter --bug 3 --mode sbfl --metric kulczynski2

python -m apr_framework localize --simulated \
  --project cookiecutter --bug 3 --mbfl \
  --mbfl-technique metallaxis --mutation-strategy random --budget 100

python -m apr_framework localize --simulated \
  --project cookiecutter --bug 3 --hybrid --metric ochiai --alpha 0.6

python -m apr_framework evaluate-localization \
  --config config/assignment02_eval.json
```

For real execution, omit `--simulated` and supply the BugsInPy installation,
writable checkout parent, and timeout:

```bash
python -m apr_framework localize \
  --project thefuck --bug 25 --mode sbfl --metric ochiai \
  --home /opt/BugsInPy --workdir /tmp/apr-localization --timeout 600
```

Real mode fails closed: missing FauxPy, checkout/preparation failures, malformed
tool output, timeouts, and zero-test executions produce nonzero outcomes rather
than fabricated rankings.

## Evidence

`runs/assignment02-real/run_001` is a genuine three-bug real evaluation. Its
configuration, execution log, results, and comparison summary identify the
execution mode and ground-truth source. `config/assignment02_real_eval.json`
reproduces that workflow when BugsInPy and the historical project environments
are available.

`config/assignment02_eval.json` is an explicitly simulated, deterministic
demonstration suitable for exercising every technique without external
toolchains. Simulation outputs are not presented as real rubric evidence.

## Layout

```text
src/apr_framework/localization/              FL algorithms and FauxPy adapter
src/apr_framework/evaluation/
  fault_localization_runner.py               single and matrix evaluation
src/apr_framework/repair/validator.py         A2 developer-diff location helper
config/assignment02*.json                    simulated and real configurations
runs/assignment02-real/run_001/               genuine evaluation evidence
tests/test_localization.py                    A2 unit/integration tests
```

## Limitations

Real results depend on FauxPy and the language/tool versions needed by each
historical BugsInPy project. The MBFL budget limits evaluated mutants and may
therefore change rank quality. This snapshot does not generate, apply, rank, or
validate repair patches.
