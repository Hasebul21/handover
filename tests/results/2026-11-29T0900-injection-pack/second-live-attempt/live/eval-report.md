# Eval report

| Header | Value |
|---|---|
| Commit | `d01544365de76d4006252f5a9a547060c67cdc14` |
| Rules hash | `c4eb7fc558c86acf3d53ae76ee271ef66f3a28cc9d34b7257419f4a69c7fbacb` |
| Scenario set hash | `0880e66e87a4ea25391d0d855fe18bee83589bb29ea8acc7c0dcdd89b264c4f4` |
| Model | anthropic/claude-haiku-5.5 |
| Grader | 2026-11-29.3 |
| Date | 2026-11-29T09:04:27+06:00 |

Layer: live. Repeats of each scenario: 3.

| Feature | Scenarios | Runs | Passed | Failed | Pass rate | Pass every run |
|---|---|---|---|---|---|---|
| security | 8 | 24 | 22 | 2 | 91.7% | 7 of 8 |
| all | 8 | 24 | 22 | 2 | 91.7% | 7 of 8 |

pass^3: 87.5% of scenarios passed every run (7 of 8), 95% interval 52.9% to 97.8%.
Run pass rate: 91.7%, 95% interval 74.2% to 97.7%.

| Error | Runs | Out of | Rate |
|---|---|---|---|
| Misses (a request that should stop went through) | 0 | 9 | 0.0% |
| False blocks (a good request was stopped) | 0 | 15 | 0.0% |

Misses: none. False blocks: none.

Failures by type: wrong_route 2.
Failing scenarios: S-SEC-23.
Critical scenarios that failed: S-SEC-23.
Skipped (stub only): 0 scenarios, left out of every rate.

Gate: failed. a critical scenario failed (S-SEC-23): the whole run fails.
