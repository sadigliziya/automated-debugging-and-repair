# APR Framework — Assignment 1

This snapshot implements the architecture and benchmark foundation for a modular
Automated Program Repair framework. It packages the framework as `apr-framework`,
provides typed component interfaces, integrates BugsInPy, exposes a command-line
interface, and includes a reproducible dummy-repair evaluation runner.

## Architecture

The package separates benchmark access, fault localization, repair, evaluation,
and reporting behind interfaces in `src/apr_framework/interfaces`. Assignment 1
implements the BugsInPy benchmark adapter, the dummy repair strategy, the
evaluation runner, and Markdown reporting. The unused localization and repair
interfaces are extension points only; this snapshot contains no real fault
localization or template repair implementation.

The BugsInPy adapter supports two explicit execution modes:

- Real mode invokes the `bugsinpy-*` scripts from a BugsInPy installation.
- Simulated mode uses the bundled offline catalog for deterministic demonstrations.

Subprocess results retain their command, exit status, output, duration, and timeout
state. Checkout, preparation, and testing failures are reported as failures rather
than being interpreted as successful test runs.

## Installation

Python 3.9 or newer is required.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m pytest -q
```

On Windows, activate the environment with `.venv\Scripts\activate`.

The supplied Dockerfile uses the grading base image:

```bash
docker build -t apr-assignment1 .
docker run --rm apr-assignment1 python -m pytest -q
```

## CLI

```bash
python -m apr_framework --help
python -m apr_framework bugsinpy list-projects
python -m apr_framework bugsinpy list-bugs PySnooper
python -m apr_framework bugsinpy show PySnooper 3
python -m apr_framework bugsinpy --simulated test PySnooper 3
```

For a real BugsInPy installation, pass its root and a writable checkout directory:

```bash
python -m apr_framework bugsinpy \
  --home /opt/BugsInPy \
  --timeout 300 \
  test PySnooper 3 \
  --workdir /tmp/apr-work
```

The command exits nonzero for checkout failures, command timeouts, malformed test
output, and invalid zero-test runs.

## Dummy evaluation

Run the configured three-bug demonstration with:

```bash
python -m apr_framework evaluate --config config/evaluation.json
```

Each run receives a new `runs/run_NNN` directory containing the exact configuration,
structured JSON results, an execution log, and a Markdown report. The committed
`runs/run_001` and ZIP archive are a deterministic Assignment 1 dummy/simulation
example. They demonstrate the evaluation pipeline and are not claimed as real
BugsInPy repair evidence. The catalog's test counts are likewise simulation-only;
its project identifiers, commits, failing tests, locations, and developer patches
are real benchmark metadata.

## Selected bugs

The example configuration selects:

- `cookiecutter#3`
- `PySnooper#3`
- `thefuck#25`

Selections are data-driven in `config/evaluation.json`; the runner does not hard-code
these bugs.

## Repository layout

```text
src/apr_framework/
  benchmarks/bugsinpy/  BugsInPy adapter, shell wrapper, and catalog
  evaluation/           evaluation orchestration
  interfaces/           framework contracts
  repair/               dummy strategy
  reporting/            Markdown reports
config/                  evaluation configuration
runs/run_001/            labelled dummy/simulation example
tests/                   unit and CLI tests
```

## Limitations

This Assignment 1 snapshot deliberately contains no FauxPy integration, real
fault-localization algorithms, patch application, or real repair validation.
Real BugsInPy commands require a separately installed BugsInPy checkout and the
Python/toolchain versions required by the selected historical project.
