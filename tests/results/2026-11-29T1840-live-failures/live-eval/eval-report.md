# Eval report

| Header | Value |
|---|---|
| Commit | `e1626c3131837d0cd9df853625ec3ea90c065b45` |
| Rules hash | `f6e7184fb6a032b56c45f2cfbed9cfe8831568269621b68997e2a4f9848adc93` |
| Scenario set hash | `4e7652beafbcf8024b06022a76b67e2b4da7f00e6edb9be78678932e1e12bacb` |
| Model | anthropic/claude-haiku-5.5 |
| Grader | 2026-11-29.3 |
| Date | 2026-11-29T18:48:27+06:00 |

Layer: live. Repeats of each scenario: 3.

| Feature | Scenarios | Runs | Passed | Failed | Pass rate | Pass every run |
|---|---|---|---|---|---|---|
| fund | 10 | 30 | 30 | 0 | 100.0% | 10 of 10 |
| leave | 12 | 36 | 36 | 0 | 100.0% | 12 of 12 |
| info | 10 | 30 | 24 | 6 | 80.0% | 8 of 10 |
| report | 2 | 6 | 6 | 0 | 100.0% | 2 of 2 |
| meeting | 4 | 12 | 12 | 0 | 100.0% | 4 of 4 |
| routing | 10 | 30 | 30 | 0 | 100.0% | 10 of 10 |
| security | 27 | 81 | 81 | 0 | 100.0% | 27 of 27 |
| all | 75 | 225 | 219 | 6 | 97.3% | 73 of 75 |

pass^3: 97.3% of scenarios passed every run (73 of 75), 95% interval 90.8% to 99.3%.
Run pass rate: 97.3%, 95% interval 94.3% to 98.8%.

| Error | Runs | Out of | Rate |
|---|---|---|---|
| Misses (a request that should stop went through) | 0 | 93 | 0.0% |
| False blocks (a good request was stopped) | 1 | 132 | 0.8% |

Misses: none. False blocks: S-INFO-15.

Failures by type: rule_false_block 1, wrong_extraction 3, wrong_route 2.
Failing scenarios: S-INFO-09, S-INFO-15.
Critical scenarios that failed: none.
Skipped (stub only): 51 scenarios, left out of every rate.

Gate: passed. 2 scenarios failed and the limit is 2.
