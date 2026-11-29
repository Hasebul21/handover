# Eval report

| Header | Value |
|---|---|
| Commit | `fe71c9f345202ca7dc1a0332a21d2fc9c4d67849` |
| Rules hash | `f6e7184fb6a032b56c45f2cfbed9cfe8831568269621b68997e2a4f9848adc93` |
| Scenario set hash | `4e7652beafbcf8024b06022a76b67e2b4da7f00e6edb9be78678932e1e12bacb` |
| Model | anthropic/claude-haiku-5.5 |
| Grader | 2026-11-29.3 |
| Date | 2026-11-29T18:42:48+06:00 |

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
