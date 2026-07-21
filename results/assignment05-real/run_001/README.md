# Assignment 5 real evaluation `run_001`

Each successful row is a genuine BugsInPy checkout using LLM-FL, LLM repair with static retrieval, real test validation, and LLM assessment.

| Bug | Status | LLM-FL locations | Retrieval steps | Candidates | Plausible | Correct | Assess queries | First plausible (s) | Total (s) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PySnooper#3 | success | 3 | 0 | 1 | 1 | 1 | 1 | 18.606681 | 18.606682 |
| thefuck#25 | success | 1 | 0 | 1 | 1 | 0 | 1 | 25.321754 | 25.321754 |

## Aggregate

```json
{
  "execution_mode": "real",
  "pipeline": "llm-fl -> llm-repair+retrieval -> llm-assessment",
  "bugs": [
    "PySnooper#3",
    "thefuck#25"
  ],
  "runs": 2,
  "successful_runs": 2,
  "llm_fl_locations": 4,
  "retrieval_steps": 0,
  "candidates": 2,
  "plausible": 2,
  "correct": 1,
  "total_time_seconds": 43.928436
}
```
