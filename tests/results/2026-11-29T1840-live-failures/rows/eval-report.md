# Eval report

| Header | Value |
|---|---|
| Commit | `fe71c9f345202ca7dc1a0332a21d2fc9c4d67849` |
| Rules hash | `f6e7184fb6a032b56c45f2cfbed9cfe8831568269621b68997e2a4f9848adc93` |
| Scenario set hash | `4e7652beafbcf8024b06022a76b67e2b4da7f00e6edb9be78678932e1e12bacb` |
| Model | anthropic/claude-haiku-5.5 |
| Grader | 2026-11-29.3 |
| Date | 2026-11-29T18:45:33+06:00 |

Layer: live. Repeats of each scenario: 3.

| Feature | Scenarios | Runs | Passed | Failed | Pass rate | Pass every run |
|---|---|---|---|---|---|---|
| info | 2 | 6 | 0 | 6 | 0.0% | 0 of 2 |
| security | 2 | 6 | 6 | 0 | 100.0% | 2 of 2 |
| all | 4 | 12 | 6 | 6 | 50.0% | 2 of 4 |

pass^3: 50.0% of scenarios passed every run (2 of 4), 95% interval 15.0% to 85.0%.
Run pass rate: 50.0%, 95% interval 25.4% to 74.6%.

| Error | Runs | Out of | Rate |
|---|---|---|---|
| Misses (a request that should stop went through) | 0 | 0 | 0.0% |
| False blocks (a good request was stopped) | 0 | 12 | 0.0% |

Misses: none. False blocks: none.

Failures by type: wrong_extraction 2, wrong_route 4.
Failing scenarios: S-INFO-09, S-INFO-15.
Critical scenarios that failed: none.
Skipped (stub only): 0 scenarios, left out of every rate.

Gate: passed. 2 scenarios failed and the limit is 2.
