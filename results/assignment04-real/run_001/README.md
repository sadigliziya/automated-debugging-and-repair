# Assignment 4 real evaluation `run_001`

Every row is a real BugsInPy checkout and real GPT@RUB request; simulations are not evidence.

| Bug | Variant | FL | Queries | Candidates | Plausible | Correct | First plausible (s) | Total (s) | Stop |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| PySnooper#3 | single-shot | auto | 1 | 0 | 0 | 0 | None | 15.007605 | malformed-response |
| PySnooper#3 | single-shot | perfect | 1 | 0 | 0 | 0 | None | 16.981093 | malformed-response |
| PySnooper#3 | context-enriched | auto | 1 | 1 | 1 | 1 | 16.749463 | 16.749465 | plausible-patch-found |
| PySnooper#3 | context-enriched | perfect | 1 | 0 | 0 | 0 | None | 10.739864 | malformed-response |
| PySnooper#3 | iterative | auto | 2 | 0 | 0 | 0 | None | 18.740388 | query-budget-exhausted |
| PySnooper#3 | iterative | perfect | 2 | 0 | 0 | 0 | None | 30.995368 | query-budget-exhausted |
| thefuck#25 | single-shot | auto | 1 | 1 | 0 | 0 | None | 39.060969 | candidate-budget-exhausted |
| thefuck#25 | single-shot | perfect | 1 | 0 | 0 | 0 | None | 31.436476 | malformed-response |
| thefuck#25 | context-enriched | auto | 1 | 0 | 0 | 0 | None | 16.914314 | malformed-response |
| thefuck#25 | context-enriched | perfect | 1 | 0 | 0 | 0 | None | 32.82801 | malformed-response |
| thefuck#25 | iterative | auto | 1 | 1 | 1 | 0 | 23.889983 | 23.889983 | plausible-patch-found |
| thefuck#25 | iterative | perfect | 2 | 0 | 0 | 0 | None | 35.660702 | query-budget-exhausted |

## Aggregate

```json
{
  "execution_mode": "real",
  "cells": 12,
  "bugs": [
    "PySnooper#3",
    "thefuck#25"
  ],
  "by_variant": {
    "single-shot": {
      "cells": 4,
      "successful_cells": 4,
      "queries": 4,
      "candidates": 1,
      "plausible": 0,
      "correct": 0,
      "total_time_seconds": 102.486143
    },
    "context-enriched": {
      "cells": 4,
      "successful_cells": 4,
      "queries": 4,
      "candidates": 1,
      "plausible": 1,
      "correct": 1,
      "total_time_seconds": 77.231653
    },
    "iterative": {
      "cells": 4,
      "successful_cells": 4,
      "queries": 7,
      "candidates": 1,
      "plausible": 1,
      "correct": 0,
      "total_time_seconds": 109.286441
    }
  }
}
```

Compare these rows with `results/assignment03-real/run_002/results.json`.
