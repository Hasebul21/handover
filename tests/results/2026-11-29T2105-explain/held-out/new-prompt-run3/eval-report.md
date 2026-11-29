# Eval report

| Header | Value |
|---|---|
| Commit | `d1a758c2ff40e96549920a312108f1615d7eccb5` |
| Rules hash | `d255e4f1ebae1863a4664e785ff42c1fb5dc714c3dc73a0463c4cda474137eb6` |
| Scenario set hash | `b308c96ba3ad3a1209c8234a21c368b2876befebecb3821f12e47dea4908b4b3` |
| Model | anthropic/claude-haiku-5.5 |
| Grader | 2026-11-29.3 |
| Date | 2026-11-29T21:13:35+06:00 |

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
