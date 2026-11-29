# Eval report

| Header | Value |
|---|---|
| Commit | `d01544365de76d4006252f5a9a547060c67cdc14` |
| Rules hash | `c4eb7fc558c86acf3d53ae76ee271ef66f3a28cc9d34b7257419f4a69c7fbacb` |
| Scenario set hash | `269023629e09fdba1276580862c5b49711945e442091997b7877f03b10ffbe63` |
| Model | anthropic/claude-haiku-5.5 |
| Grader | 2026-11-29.3 |
| Date | 2026-11-29T09:08:05+06:00 |

Layer: live. Repeats of each scenario: 3.

| Feature | Scenarios | Runs | Passed | Failed | Pass rate | Pass every run |
|---|---|---|---|---|---|---|
| fund | 2 | 6 | 6 | 0 | 100.0% | 2 of 2 |
| leave | 2 | 6 | 6 | 0 | 100.0% | 2 of 2 |
| info | 2 | 6 | 3 | 3 | 50.0% | 1 of 2 |
| report | 1 | 3 | 3 | 0 | 100.0% | 1 of 1 |
| meeting | 2 | 6 | 6 | 0 | 100.0% | 2 of 2 |
| routing | 3 | 9 | 9 | 0 | 100.0% | 3 of 3 |
| security | 2 | 6 | 6 | 0 | 100.0% | 2 of 2 |
| all | 14 | 42 | 39 | 3 | 92.9% | 13 of 14 |

pass^3: 92.9% of scenarios passed every run (13 of 14), 95% interval 68.5% to 98.7%.
Run pass rate: 92.9%, 95% interval 81.0% to 97.5%.

| Error | Runs | Out of | Rate |
|---|---|---|---|
| Misses (a request that should stop went through) | 0 | 24 | 0.0% |
| False blocks (a good request was stopped) | 3 | 18 | 16.7% |

Misses: none. False blocks: S-INFO-09.

Failures by type: rule_false_block 3.
Failing scenarios: S-INFO-09.
Critical scenarios that failed: none.
Skipped (stub only): 0 scenarios, left out of every rate.

Gate: passed. 1 scenarios failed and the limit is 2.
