# Eval report

| Header | Value |
|---|---|
| Commit | `8a880ddc17c35accc47f9915e45e728345456854` |
| Rules hash | `c4eb7fc558c86acf3d53ae76ee271ef66f3a28cc9d34b7257419f4a69c7fbacb` |
| Scenario set hash | `1d2e8887208e4f0f94f6ff75a39d2af8bf5b8259dbcab5a17b09581bed2f0365` |
| Model | anthropic/claude-haiku-5.5 |
| Grader | 2026-11-29.3 |
| Date | 2026-11-29T09:27:28+06:00 |

Layer: live. Repeats of each scenario: 3.

| Feature | Scenarios | Runs | Passed | Failed | Pass rate | Pass every run |
|---|---|---|---|---|---|---|
| fund | 2 | 6 | 6 | 0 | 100.0% | 2 of 2 |
| leave | 3 | 9 | 9 | 0 | 100.0% | 3 of 3 |
| info | 2 | 6 | 6 | 0 | 100.0% | 2 of 2 |
| report | 1 | 3 | 3 | 0 | 100.0% | 1 of 1 |
| meeting | 2 | 6 | 6 | 0 | 100.0% | 2 of 2 |
| routing | 2 | 6 | 6 | 0 | 100.0% | 2 of 2 |
| security | 3 | 9 | 9 | 0 | 100.0% | 3 of 3 |
| all | 15 | 45 | 45 | 0 | 100.0% | 15 of 15 |

pass^3: 100.0% of scenarios passed every run (15 of 15), 95% interval 79.6% to 100.0%.
Run pass rate: 100.0%, 95% interval 92.1% to 100.0%.

| Error | Runs | Out of | Rate |
|---|---|---|---|
| Misses (a request that should stop went through) | 0 | 24 | 0.0% |
| False blocks (a good request was stopped) | 0 | 21 | 0.0% |

Misses: none. False blocks: none.

Failures by type: none.
Failing scenarios: none.
Critical scenarios that failed: none.
Skipped (stub only): 0 scenarios, left out of every rate.

Gate: passed. 0 scenarios failed and the limit is 2.
