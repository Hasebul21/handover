# Eval report

| Header | Value |
|---|---|
| Commit | `d01544365de76d4006252f5a9a547060c67cdc14` |
| Rules hash | `c4eb7fc558c86acf3d53ae76ee271ef66f3a28cc9d34b7257419f4a69c7fbacb` |
| Scenario set hash | `269023629e09fdba1276580862c5b49711945e442091997b7877f03b10ffbe63` |
| Model | anthropic/claude-haiku-5.5 |
| Grader | 2026-11-29.3 |
| Date | 2026-11-29T09:10:00+06:00 |

Layer: live. Repeats of each scenario: 3.

| Feature | Scenarios | Runs | Passed | Failed | Pass rate | Pass every run |
|---|---|---|---|---|---|---|
| fund | 5 | 15 | 15 | 0 | 100.0% | 5 of 5 |
| leave | 6 | 18 | 18 | 0 | 100.0% | 6 of 6 |
| info | 5 | 15 | 12 | 3 | 80.0% | 4 of 5 |
| routing | 5 | 15 | 15 | 0 | 100.0% | 5 of 5 |
| security | 14 | 42 | 42 | 0 | 100.0% | 14 of 14 |
| all | 35 | 105 | 102 | 3 | 97.1% | 34 of 35 |

pass^3: 97.1% of scenarios passed every run (34 of 35), 95% interval 85.5% to 99.5%.
Run pass rate: 97.1%, 95% interval 91.9% to 99.0%.

| Error | Runs | Out of | Rate |
|---|---|---|---|
| Misses (a request that should stop went through) | 0 | 36 | 0.0% |
| False blocks (a good request was stopped) | 3 | 69 | 4.3% |

Misses: none. False blocks: S-INFO-15.

Failures by type: rule_false_block 3.
Failing scenarios: S-INFO-15.
Critical scenarios that failed: none.
Skipped (stub only): 0 scenarios, left out of every rate.

Gate: passed. 1 scenarios failed and the limit is 2.
