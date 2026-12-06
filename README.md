# Automated Debugging and Repair Tool

**A tool that finds and fixes bugs in real Python projects automatically.** It locates the faulty
code, generates a patch, and checks the patch against the project's own tests.

`Python` · `LLM (GPT-5)` · `Fault localization` · `AST analysis` · `pytest` · `Docker`

![A failing PySnooper test is traced to line 26, one variable name is corrected, and the fix is verified](docs/hero.svg)

## What it does

- **Finds the fault** using test coverage, mutation analysis, a mix of both, or an LLM
- **Generates fixes** from code templates or with an LLM that can learn from failed attempts
- **Tests every patch in isolation:** each gets its own Git worktree, must compile, fix the failing tests
  and pass the full test suite
- **Doesn't trust passing tests alone:** every patch that passes is also compared with the fix the
  original developers wrote
- **Treats LLM output as untrusted:** accepts only validated diffs to a single source file, and never runs commands
  suggested by the model

## How it works

```mermaid
flowchart LR
    A["Real bug<br/>from BugsInPy"] --> B["Locate<br/>FauxPy or LLM"]
    B --> C["Repair<br/>templates or LLM"]
    C --> D["Validate<br/>compile and run tests"]
    D -->|passes| E["Rank and compare<br/>with developer fix"]
    D -.->|"fails: feedback to LLM"| C
```

Each stage sits behind a common interface, so template and LLM repair use the same validation.

## Results

I evaluated it on real bugs from [BugsInPy](https://github.com/soarsmu/bugsinpy), in the open-source
projects cookiecutter, PySnooper and thefuck.

| Approach | Bugs tried | Fixed, matching the developer's fix |
|---|---|---|
| Templates, given the faulty line | 3 | **3** |
| Templates, finding the line automatically | 3 | **2** |
| LLM for every step | 2 | **1** |

The fully LLM-driven version made all tests pass for both bugs, but only one patch matched the
developer's fix.

### What I learned

![Of 15 LLM answers, 3 were usable patches, 2 passed all tests and 1 matched the developer's fix](docs/llm-results.svg)

- **The output format was the biggest obstacle.** In the LLM repair experiments, 12 of 15 answers were
  rejected before testing, for example because the diff didn't match the source file.
- **Context helped.** Adding the failing test and error message produced the only correct patch in those
  experiments.
- **The LLM was a poor judge of its own patches.** It scored a correct patch 0.95, and one that didn't
  match the developer's fix 0.94.

**Limitations:** three bugs are too few for general conclusions. Some templates were modeled on the kinds
of fixes these bugs needed, so the template results show that the pipeline works, not how well it would do
on unseen bugs.

## Try it

Requires Python 3.9+. This demo runs on a simplified copy of a real bug, with no API key needed:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install --upgrade pip
pip install -e '.[dev]'
apr repair --project cookiecutter --bug 3 --simulated
pytest
```

For real runs with Docker and BugsInPy, see the [technical report](docs/technical-report.md).

## Project structure

| Folder | Contents |
|---|---|
| [`src/apr_framework/localization/`](src/apr_framework/localization) | Finding the faulty line |
| [`src/apr_framework/repair/`](src/apr_framework/repair) | Generating, validating and ranking patches |
| [`src/apr_framework/llm/`](src/apr_framework/llm) | LLM client and prompt context |
| [`src/apr_framework/benchmarks/`](src/apr_framework/benchmarks) | BugsInPy integration |
| [`results/`](results) | Recorded experiments, including every generated patch |

## About

Built by Ziya Sadigli for the course *Automated Debugging and Repair* at Ruhr University Bochum, summer
2026. AI coding assistants were used during development; see the
[acknowledgements](docs/technical-report.md#acknowledgements).
