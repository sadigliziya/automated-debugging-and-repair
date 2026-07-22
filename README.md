# Automated Program Repair Framework — Assignments 1–3

This repository contains a real, end-to-end implementation of the first three
assignments:

- Assignment 1: BugsInPy checkout, preparation, testing, evaluation, and run
  artifacts.
- Assignment 2: real FauxPy SBFL/MBFL, two spectrum-metric extensions,
  pre-validation mutant selection, and hybrid localization.
- Assignment 3: real-source template repair, isolated validation, developer
  patch comparison, automated/perfect localization, and plausible-patch
  ranking.

Only Assignments 1–3 are implemented in this snapshot. Catalog simulations
remain available only as explicitly labelled demonstrations; the evidence
described below comes from real BugsInPy checkouts and real commands.

## Reproducible environment

The supported grading environment is exactly `ubuntu:24.04`. The Dockerfile
installs these system prerequisites:

- Python 3, `venv`, and Python development headers
- Git
- `build-essential` for native dependencies in historical projects
- `dos2unix`

It creates `/opt/venv`, installs `.[dev,fauxpy]`, and runs as an unprivileged
user so permission-sensitive project tests behave normally.

```bash
docker build --no-cache -t apr-framework .
docker run --rm apr-framework python -c "import apr_framework; print(apr_framework.__version__)"
docker run --rm apr-framework pytest -q
docker run --rm apr-framework python -m apr_framework --help
```

The final all-in-one verification (tests, help, real A1/A2/A3, and artifact
schema/log/diff checks) is:

```bash
docker run --rm \
  -v "$PWD/workspace/BugsInPy:/opt/BugsInPy:ro" \
  apr-framework bash scripts/verify_ubuntu.sh
```

For real runs, clone the official BugsInPy repository into the ignored
`workspace/` directory, then mount this repository at `/app`:

```bash
git clone https://github.com/soarsmu/bugsinpy.git workspace/BugsInPy
docker run --rm -v "$PWD:/app" apr-framework \
  python -m apr_framework bugsinpy --home /app/workspace/BugsInPy \
  --timeout 300 test PySnooper 3 --workdir /tmp/apr-a1
```

On a non-Docker installation, `BUGSINPY_HOME` may replace `--home`:

```bash
export BUGSINPY_HOME="$PWD/workspace/BugsInPy"
python -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[dev,fauxpy]'
```

Every real command also accepts explicit `--workdir` and `--timeout` options.
Evaluation output roots are configured with `output_dir` or overridden with
`--output-dir`.

## Assignment 1 — reliable BugsInPy lifecycle

All BugsInPy shell knowledge is contained in
`benchmarks/bugsinpy/shell.py`; callers use the typed
`BugsInPyBenchmark` adapter. The real lifecycle is:

```text
absolute work directory
  -> checked subprocess checkout
  -> isolated bug-specific virtualenv preparation
  -> checked setup commands
  -> declared benchmark test command
  -> structured TestResult
```

Checkout, dependency preparation, setup, pytest/tox-compatible execution, and
timeouts preserve command, exit code, stdout, stderr, duration, and timeout
state. Pytest exit 1 is accepted only when reported failing tests prove a valid
red suite. Collection errors, tracebacks, zero tests, other nonzero exits, and
timeouts are errors and make the CLI nonzero.

Historical environments receive narrowly scoped compatibility during
preparation: self-referential frozen VCS requirements and Ubuntu's invalid
`pkg-resources==0.0.0` entry are removed; a current Python-3.12-compatible test
runner is installed; Click 7.0 is retained for the selected cookiecutter
revision; and the removed `imp.load_source` API is supplied from `importlib`
without editing benchmark source.

Tested real command:

```bash
python -m apr_framework bugsinpy \
  --home workspace/BugsInPy --timeout 300 \
  test PySnooper 3 --workdir /tmp/apr-a1
```

The buggy `PySnooper#3` result is a valid real red run: one test executed and
failed (`tests/test_pysnooper.py::test_file_output`).

## Assignment 2 — real FauxPy localization

`localize` defaults to real execution. It checks out and prepares a unique
bug-specific workspace before invoking FauxPy with the prepared dependencies.
Every run accepts explicit input/work/output directories and only parses the
single newly created report. Missing databases, malformed rows, absent exact
technique files, subprocess errors, and timeouts fail explicitly. There is no
silent fallback from a requested real localization run.

Examples:

```bash
# SBFL baseline or extensions
python -m apr_framework localize --project cookiecutter --bug 3 \
  --metric ochiai --home workspace/BugsInPy --workdir /tmp/apr-fl
python -m apr_framework localize --project cookiecutter --bug 3 \
  --metric kulczynski2 --home workspace/BugsInPy --workdir /tmp/apr-fl
python -m apr_framework localize --project cookiecutter --bug 3 \
  --metric custom --home workspace/BugsInPy --workdir /tmp/apr-fl

# MBFL all-mutant baseline and seeded budget selection
python -m apr_framework localize --project PySnooper --bug 3 --mbfl \
  --mbfl-technique metallaxis --mutation-strategy all --budget 100 \
  --home workspace/BugsInPy --workdir /tmp/apr-fl
python -m apr_framework localize --project PySnooper --bug 3 --mbfl \
  --mbfl-technique metallaxis --mutation-strategy random --budget 3 --seed 42 \
  --home workspace/BugsInPy --workdir /tmp/apr-fl

# Hybrid over real SBFL and MBFL from the same prepared checkout
python -m apr_framework localize --project thefuck --bug 25 --hybrid \
  --metric kulczynski2 --mbfl-technique metallaxis \
  --mutation-strategy random --budget 3 --alpha 0.6 \
  --home workspace/BugsInPy --workdir /tmp/apr-fl
```

The Kulczynski2 and custom formulas consume the `Ef`, `Ep`, `Nf`, and `Np`
values loaded from FauxPy's real SQLite spectrum. Provenance records the
database, formula module, metric, and failing/passing totals. No known faulty
line is used to seed scores.

The MBFL pytest plugin measures FauxPy's generated mutant list, selects the
seeded subset before validation, resets stable IDs, and records generated,
selected, evaluated, generation time, validation time, and total subprocess
time. Hybrid runs real SBFL and budgeted MBFL in the same checkout, normalizes
their real scores deterministically, and records both inputs and `alpha`.

### Real three-bug comparison

Run:

```bash
python -m apr_framework evaluate-localization \
  --config config/assignment02_real_eval.json
```

Evidence: `runs/assignment02-real/run_001/`. All 18 cells are real.
Ground truth is derived after localization from each checkout's buggy-to-fixed
Git diff and is marked `used_for_localization: false`.

| Technique | cookiecutter#3 | PySnooper#3 | thefuck#25 | Top-1 |
| --- | ---: | ---: | ---: | ---: |
| SBFL Ochiai | 13 | not localized | 1 | 0.333 |
| SBFL Kulczynski2 | 13 | not localized | 1 | 0.333 |
| SBFL custom | 13 | not localized | 1 | 0.333 |
| MBFL Metallaxis, all | not localized | not localized | not localized | 0.000 |
| MBFL Metallaxis, random budget 3 | not localized | not localized | not localized | 0.000 |
| Hybrid, alpha 0.6 | 13 | not localized | 2 | 0.000 |

Measured mutant reduction was 5 to 3 for cookiecutter and 10 to 3 for
PySnooper. thefuck generated only 2 mutants, so a budget of 3 correctly kept
both. The extensions do not improve rank on this small sample; this negative
result is reported rather than rewritten.

## Assignment 3 — real template repair

The default `repair` path is real:

```text
CLI
  -> BugsInPy checkout and preparation
  -> live FauxPy SBFL or developer-diff perfect locations
  -> actual checked-out source files
  -> template candidates and unified diffs
  -> disposable Git worktree per candidate
  -> py_compile
  -> initially failing tests
  -> full project regression suite
  -> plausible/correct classification
  -> ranking of plausible patches
  -> JSON, log, developer patch, and candidate-diff artifacts
```

Implemented textbook templates include comparison, arithmetic, off-by-one,
boolean, and None-guard changes. Three mined templates cover the selected real
fix shapes: missing keyword arguments, wrong identifiers, and regex anchors.
Search respects the global budget, template list, suspicious-line limit, and a
breadth allocation that prevents the first ranked line from consuming the
entire budget.

Each candidate starts from buggy `HEAD` in a disposable Git worktree. The
prepared environment and BugsInPy runtime inputs are linked/copied in, the
candidate is written to the real file and compiled, and targeted tests run
before the full suite. All command output and cleanup status are retained.
Crashes, empty suites, collection errors, and timeouts are never plausible.

Correctness compares normalized production edits against `git diff HEAD
<fixed_commit>` using file paths, hunk locations, removals, and additions.
Regression-test hunks are excluded because BugsInPy injects fixed tests into the
buggy checkout. Perfect FL locations are derived from that same developer diff.
Automated FL consumes only the live FauxPy result and never falls back to the
known line.

Examples:

```bash
python -m apr_framework repair --project cookiecutter --bug 3 \
  --fl-mode auto --metric ochiai --budget 100 --max-lines 15 \
  --templates regex_anchor,identifier_substitution,add_keyword_argument \
  --home workspace/BugsInPy --workdir /tmp/apr-repair \
  --output-dir results/repair

python -m apr_framework repair --project PySnooper --bug 3 \
  --fl-mode perfect --home workspace/BugsInPy \
  --workdir /tmp/apr-repair --output-dir results/repair

python -m apr_framework evaluate-repair \
  --config config/assignment03_real_eval.json
```

### Real three-bug repair matrix

Final evidence: `results/assignment03-real/run_002/`.

| Bug | FL | Candidates | Plausible | Correct | Correct rank: generated -> ranked |
| --- | --- | ---: | ---: | ---: | --- |
| cookiecutter#3 | automated | 57 | 1 | 1 | 1 -> 1 |
| cookiecutter#3 | perfect | 5 | 1 | 1 | 1 -> 1 |
| PySnooper#3 | automated | 44 | 0 | 0 | n/a |
| PySnooper#3 | perfect | 18 | 1 | 1 | 1 -> 1 |
| thefuck#25 | automated | 19 | 1 | 1 | 1 -> 1 |
| thefuck#25 | perfect | 7 | 1 | 1 | 1 -> 1 |

Automated FL repairs 2/3 bugs; perfect FL repairs 3/3. PySnooper's developer
line 26 is absent from the real FauxPy spectrum, so automated repair honestly
cannot target it. In every successful real run there is one plausible patch,
so the simplicity ranker has no opportunity to improve its plausible-only
position; `ranking_improved` is `false`. The implementation and unit tests also
cover selectable generation/FL-score/simplicity ordering, but no improvement is
claimed from ranking implausible candidates.

The full project suites required small harness compatibility for historical
pytest idioms and Python 3.12. This is loaded only for full regression runs and
does not change benchmark production source. Representative successful full
suites include cookiecutter (262 passed) and thefuck (610 passed, 51 skipped).

## Assignment 4: LLM-based APR

Assignment 4 adds `LLMRepair`, a second implementation of the existing
`RepairAlgorithm` contract. It consumes the same `RepairContext` as the
traditional backend and returns the same `RepairResult`/unified-diff candidate
shape. Consequently, automated/perfect FL, the BugsInPy checkout, developer
diff, candidate artifact writer, and isolated `RealPatchValidator` remain the
single shared pipeline rather than being duplicated.

Install the LLM extra and configure GPT@RUB through the process environment:

```bash
python -m pip install -e '.[dev,fauxpy,llm]'
export GPT_RUB_API_KEY='<provided securely by GPT@RUB>'
export GPT_RUB_BASE_URL='https://the-configured-openai-compatible-endpoint'
export GPT_RUB_MODEL='the-configured-model-id'
```

Never place these values in `.env`, configuration JSON, Docker build arguments,
or Git. Results record the model and base URL but the client has no
serialization path for the API key. The `openai` package is imported lazily, so
package imports, CLI help, and scripted tests work without credentials. Real
mode uses non-streaming `chat.completions.create`; missing credentials or a
missing/unsupported model fails explicitly.

GPT@RUB compatibility was verified against the configured GPT-5 deployment.
Its chat-completions gateway accepts the minimal non-streaming request but
rejects `temperature`, `max_tokens`, and `max_completion_tokens`. Production
therefore uses an explicit request policy: `chat_completions`, no provider-side
token-limit field, and provider-default temperature. The framework still
enforces query, candidate, iteration, timeout, prompt-context, feedback, and
retrieval budgets. Deployments that support the optional fields can select
them through `GPT_RUB_TOKEN_PARAMETER` and
`GPT_RUB_TEMPERATURE_SUPPORTED`; arbitrary HTTP 400 responses are never retried
as compatibility guesses.

### Prompt and safe patch protocol

The initial prompt has four bounded sections:

1. project, bug, source path, suspicious line, rank, score, and enclosing symbol;
2. the smallest AST-enclosing function/class, falling back to a line window;
3. independently selected context enrichments; and
4. a strict response contract requiring one single-file unified diff.

The parser accepts a bare diff or one `diff`/`patch` fence. It rejects empty or
multiple blocks, malformed hunks, absolute paths, traversal, renames, new files,
test edits, unexpected files, and context that does not match the checked-out
source. Diff application happens in memory. Model prose and commands are never
executed; only an accepted source diff reaches the existing validator.

Two independent enrichments are implemented:

- `failing-tests`: real test-file bodies from BugsInPy metadata;
- `error-traceback`: the real failing-test output, assertion, and traceback.

Both use deterministic head/tail truncation. Defaults are 8,000 source, 6,000
test, 6,000 error, and 4,000 feedback characters; every limit is configurable.
Disabled sections are completely absent from the prompt and result metadata
records each toggle.

```bash
python -m apr_framework repair --technique llm \
  --project thefuck --bug 25 --fl-mode auto --metric ochiai \
  --model "$GPT_RUB_MODEL" --temperature 0 --max-candidates 1 \
  --query-budget 2 --candidate-budget 2 \
  --home workspace/BugsInPy --workdir /tmp/apr-a4 \
  --output-dir results/a4-single

python -m apr_framework repair --technique llm \
  --project PySnooper --bug 3 --fl-mode perfect \
  --context failing-tests error-traceback \
  --iterative --max-iterations 2 --query-budget 2 \
  --feedback-limit 3500 --home workspace/BugsInPy \
  --workdir /tmp/apr-a4 --output-dir results/a4-iterative
```

Automated mode consumes the live FauxPy SBFL result and records its backend,
metric, scores, ranks, and report provenance. Ground truth is obtained only
afterward for correctness comparison. Perfect mode maps production edits from
`git diff HEAD <fixed_commit>` into the buggy checkout.

### Iterative feedback and stopping

Iterative mode preserves the system/user/assistant history. After a rejected
response or failed real validation it appends bounded parsing, compilation,
targeted-test, assertion/traceback, patch-application, or regression feedback
and requests a revised complete diff. It stops on a plausible patch, explicit
`CANNOT_IMPROVE`, iteration/query/candidate exhaustion, or a nonrecoverable API
failure. Transient timeouts, connection failures, rate limits, and 5xx errors
receive bounded exponential-backoff retries. Every request records duration,
model, temperature, finish reason, token usage when supplied, parsing and
validation status, iteration, safe conversation content, and stop reason.

The credential-free integration smoke test is:

```bash
python scripts/verify_llm_fake.py
```

The required genuine matrix is configured in
`config/assignment04_real_eval.json`: PySnooper#3 and thefuck#25, each under
single-shot, both-enrichments, and iterative repair, with automated and perfect
FL (12 cells total).

```bash
python -m apr_framework evaluate-llm-repair \
  --config config/assignment04_real_eval.json
```

The genuine matrix is stored in `results/assignment04-real/run_001/`. All 12
cells used real GPT@RUB requests and real isolated BugsInPy validation: 15
queries produced three syntactically valid candidates, two plausible patches,
and one developer-diff-correct patch. Context-enriched PySnooper with automated
FL produced the correct patch in 16.749463 seconds. Iterative thefuck with
automated FL produced a plausible but developer-diff-incorrect patch in
23.889983 seconds. The remaining cells honestly record malformed responses,
one non-plausible candidate, or two-query exhaustion.

Context enrichment was the only A4 variant to produce a correct patch (four
queries, one plausible/correct); single-shot used four queries and produced no
plausible patch. Iterative repair used seven queries and recovered one
plausible but incorrect patch. Both plausible results came from automated FL;
perfect-FL cells did not overcome response-format failures in this small run.
The full per-cell timings, context flags, conversations, diffs, localization
provenance, and stop reasons are retained with the artifacts.

LLM output is nondeterministic and the two-bug sample is too small for general
claims; query/context limits can also trade repair quality for cost. A
plausible patch remains only test-adequate until developer-diff comparison
establishes correctness.

## Assignment 5: fully LLM-driven APR

Assignment 5 makes all three core stages selectable LLM components while
preserving the existing interfaces and genuine BugsInPy/test validation:

```text
LLM fault localization -> LLM repair + static retrieval -> LLM assessment
```

### LLM fault localization

`--backend llm` is a real-only localization backend. It checks out and prepares
the bug, requires a valid red baseline, and sends bounded real source regions,
failing-test bodies, and actual error output to GPT@RUB. It accepts only strict
JSON locations, validates every path and line against the checkout, removes
test files and duplicates, and returns the same ranked `FaultLocation` format
as Assignment 2. The developer patch is not available to the prompt or parser;
the evaluation layer may compare the final ranking with ground truth only after
localization finishes.

```bash
python -m apr_framework localize --backend llm \
  --project PySnooper --bug 3 --model "$GPT_RUB_MODEL" \
  --query-budget 1 --max-output-tokens 1000 \
  --home workspace/BugsInPy --workdir /tmp/apr-a5-fl \
  --output-dir results/a5-fl
```

The result metadata records the model, temperature, request duration, finish
reason, token counts when supplied, evidence bounds, query count, workspace,
and real execution provenance. Invalid, empty, unsafe, or out-of-range model
rankings fail explicitly; catalog data is never substituted.

### Semantic patch assessment

`--assess` scores every plausible patch with its original source region, diff,
and formerly failing tests. Responses must be strict JSON with a score in
`[0,1]` and a short rationale. Plausible patches are stably re-ranked by score;
the artifacts retain their before/after ranks and correct-patch rank. Invalid
responses, API failures, and budget-exhausted patches receive score `0` and are
marked non-favorable rather than silently promoted. Concise rationales are
stored, but hidden chain-of-thought is neither requested nor recorded.

### Safe context retrieval

Before proposing a patch, the model may emit exactly one allow-listed command:

```text
RETRIEVE: get_function_definition("name")
RETRIEVE: get_class_definition("name")
RETRIEVE: find_usages("name")
```

The tools use Python AST/text inspection only and never import or execute the
checked-out project. Identifiers, resolved paths, result counts, snippet sizes,
syntax failures, duplicate definitions, and the total retrieval budget are all
bounded. Unsupported tools and path/shell-like arguments are rejected. Each
attempt persists `retrieval_trace.json` with tool, argument, status, files,
lines, truncation, and elapsed time.

### One-command full pipeline and evaluation

```bash
python -m apr_framework repair \
  --project thefuck --bug 25 --fl-backend llm --technique llm \
  --context failing-tests error-traceback --iterative \
  --retrieval-budget 3 --assess --model "$GPT_RUB_MODEL" \
  --home workspace/BugsInPy --workdir /tmp/apr-a5 \
  --output-dir results/a5-single

python -m apr_framework evaluate-full-llm \
  --config config/assignment05_real_eval.json
```

The evaluator fixes the common experiment set to PySnooper#3 and thefuck#25.
Each successful case writes the normal repair evidence plus
`localization.json`, `retrieval_trace.json`, and `assessment.json`; the top-level
result aggregates LLM-FL locations, retrieval steps, candidates, plausible and
correct patches, and time. The credential-free component/pipeline verifier is:

```bash
python scripts/verify_full_llm_fake.py
```

The genuine full-pipeline evidence is in
`results/assignment05-real/run_001/`. Both bugs completed real LLM-FL, repair,
isolated validation, and semantic assessment (six model queries total).
PySnooper's LLM-FL ranked the real fault first and its patch was plausible and
developer-diff-correct; the assessor retained rank 1 with score 0.95. thefuck's
LLM-FL did not rank changed line 13; its generated patch passed the suites but
did not match the developer patch. The assessor nevertheless scored it 0.94,
showing weak semantic discrimination and possible overfitting in this sample.
Both repair responses directly emitted patches, so retrieval remained
available but unused; the zero-step traces and
`patch-produced-without-retrieval` stop reasons are recorded honestly.

The measured repair-stage time was 43.928436 seconds across both A5 runs;
localization, repair, and assessment components totaled 187.324113 seconds.
`results/course-wide-comparison.md` compares genuine A3, all three A4 variants,
and A5 outcomes and discusses FL quality, enrichment, iteration, assessment,
retrieval, failures, and threats to validity.

LLM judgments remain nondeterministic, score calibration is model-dependent,
static retrieval cannot resolve dynamic dispatch, and test-passing patches can
still be semantically wrong. Developer-diff correctness remains an evaluation
oracle, never prompt input.

## Artifacts and execution modes

Real evaluation directories contain:

- `config.json`: exact configuration, versions, environment, and real mode.
- `results.json`: per-run structured results and aggregate metrics.
- `comparison_summary.json`: Assignment 2 aggregate ranks/accuracy.
- `execution.log`: timestamped commands and outcomes.
- `localization.json`: live automated-FL result and provenance (Assignment 3).
- `developer.patch`: the actual buggy-to-fixed Git diff.
- `candidate_diffs/*.patch`: every generated unified diff.
- `conversation_trace.json`: safe assistant/revision history for LLM repair.
- `retrieval_trace.json`: validated A5 tool calls and bounded static results.
- `assessment.json`: semantic scores, concise rationales, and reranking data.

`workspace/` is ignored because checkouts and virtualenvs are reproducible and
large. Run/result evidence is not ignored; `.gitignore` explicitly permits
their `execution.log` files.

Optional demonstrations are explicit:

```bash
python -m apr_framework localize --project cookiecutter --bug 3 --simulated
python -m apr_framework repair --project cookiecutter --bug 3 --simulated
python -m apr_framework evaluate-localization --config config/assignment02_eval.json
python -m apr_framework evaluate-repair --config config/assignment03_eval.json
```

Their artifacts state `execution_mode: simulated` and are not rubric evidence
for the real evaluations above.

## Architecture

- `benchmarks/bugsinpy/`: typed adapter, lifecycle shell wrapper, and optional
  offline catalog.
- `localization/`: requests/results, real FauxPy adapter, spectrum formulas,
  mutant strategy/plugin, normalization, and hybrid combination.
- `repair/`: templates, ranking, developer-diff utilities, real pipeline,
  real-source generator, and isolated validator.
- `evaluation/`: reusable run allocation/logging plus Assignment 1–5 runners.
- `tests/`: unit/failure tests and integration primitives for real files,
  diffs, isolation, provenance, timeout, and structured schemas.

The main interface decision is to keep external tools behind adapters. BugsInPy
commands never leak beyond `BugsInPyShell`; FauxPy invocation/report parsing is
owned by `FauxPyAdapter`; repair code consumes typed fault locations and a
benchmark interface. This keeps simulation explicit and lets tests replace
individual boundaries without replacing the real pipeline.

## Known limitations

- Results cover three bugs and should not be generalized to all BugsInPy.
- FauxPy 0.7.0 does not cover PySnooper#3's changed line in this environment.
- Historical projects require compatibility packages/harness behavior on
  Python 3.12; these decisions are recorded and benchmark source remains clean.
- Real runs download project dependencies and therefore require network access
  unless package caches are pre-populated.
- Ranking cannot demonstrate improvement when only one patch is plausible; the
  final evidence reports no improvement instead of ranking invalid patches.

The committed evidence records both the exact configuration and execution mode;
simulated demonstrations are never presented as real benchmark results.

## Acknowledgements

### AI-assisted development

OpenAI Codex 5.6 Sol and Claude Code Opus 4.8 was used selectively as an AI coding assistant across Assignments
1–5 for implementation support, code review, test generation, debugging,
documentation and verification.

### Third-party software

This project uses the following external tools and libraries:

- [BugsInPy](https://github.com/soarsmu/bugsinpy) for benchmark projects and
  developer patches.
- [FauxPy](https://github.com/atom-sw/fauxpy) as the fault-localization backend.
- OpenAI-compatible GPT@RUB API (Access via RUB VPN).
