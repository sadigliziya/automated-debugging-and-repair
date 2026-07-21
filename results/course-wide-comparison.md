# Course-wide comparison on PySnooper#3 and thefuck#25

All rows below are genuine executions. A3 covers automated and perfect FL for
both bugs (four runs); each A4 row likewise covers four cells. A5 covers one
fully LLM-driven run per bug. Times in the main table are repair-stage times;
A5 additionally measured 187.324113 seconds across localization, repair, and
assessment components.

| Approach | FL | Repair | Assessment | Runs | LLM queries | Candidates | Plausible | Correct | First plausible (s) | Repair time (s) | FL ranks | Correct rank before/after | Retrieval steps |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | --- | ---: |
| A3 traditional | SBFL + perfect | templates | tests + developer diff | 4 | 0 | 88 | 3 | 3 | n/a, 4.298694, 5.884312, 6.099690 | 129.645458 | n/a, 1, 1, 1 | n/a, 1/1, 1/1, 1/1 | 0 |
| A4 single-shot | SBFL + perfect | LLM | tests + developer diff | 4 | 4 | 1 | 0 | 0 | all n/a | 102.486143 | n/a, 1, 1, 1 | all n/a | 0 |
| A4 context-enriched | SBFL + perfect | LLM + tests/traceback | tests + developer diff | 4 | 4 | 1 | 1 | 1 | 16.749463, others n/a | 77.231653 | n/a, 1, 1, 1 | 1/1, others n/a | 0 |
| A4 iterative | SBFL + perfect | iterative LLM | tests + developer diff | 4 | 7 | 1 | 1 | 0 | 23.889983, others n/a | 109.286441 | n/a, 1, 1, 1 | all n/a | 0 |
| A5 full LLM | LLM-FL | LLM + retrieval available | LLM score + tests + developer diff | 2 | 6 | 2 | 2 | 1 | 18.606681, 25.321754 | 43.928436 | 1, n/a | 1/1, n/a | 0 |

## Findings

- Automated FL outperformed perfect FL in this particular A4 sample: both A4
  plausible outcomes came from automated FL. This does not establish a general
  advantage; model response validity dominated location quality, and perfect
  locations were still rank 1 by construction.
- Context enrichment had the strongest A4 outcome: PySnooper automated FL with
  failing-test and traceback context produced the only A4 correct patch.
  Single-shot produced none. The four enriched cells also used fewer total
  repair seconds than the four single-shot cells in this run.
- Iteration increased requests from four to seven. It recovered one plausible
  thefuck patch, but developer-diff comparison classified it incorrect. Three
  iterative cells exhausted their two-query budget after malformed revisions.
- A5 LLM-FL ranked PySnooper's real faulty line first, whereas the A3/A4 FauxPy
  ranking did not contain it. For thefuck, FauxPy ranked the real fault first,
  while LLM-FL returned line 10 and did not rank the changed line 13.
- Both A5 repair calls produced patches directly, so the retrieval tools were
  available but not invoked. This experiment therefore provides no empirical
  evidence that retrieval improved repair; the zero-step traces record that
  outcome explicitly.
- Assessment preserved the only available rank in each run. It scored the
  correct PySnooper patch 0.95 and the developer-diff-incorrect thefuck patch
  0.94. The close, favorable scores show weak discrimination in this sample and
  demonstrate that a confident semantic rationale does not eliminate
  test-suite overfitting.

## Limitations and threats to validity

Two historical Python bugs and one nondeterministic model snapshot are too
small for general conclusions. Automated and perfect cells used separate fresh
checkouts, response validity varied across calls, and exact developer-diff
matching is stricter than behavioral equivalence. Component-time totals omit
unmeasured orchestration gaps. Static retrieval cannot resolve all dynamic
dispatch, and no model chose to call a retrieval tool in the two A5 runs.
