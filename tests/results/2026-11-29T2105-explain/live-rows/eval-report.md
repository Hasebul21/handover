# Eval report

| Header | Value |
|---|---|
| Commit | `181ceeb6f55e3095d8ee8b540577e95f0d02a6f0` |
| Rules hash | `ac954641460c2c7bceb85205ad604b2ee5337ad5332c528e0adf00bc32bbe945` |
| Scenario set hash | `b308c96ba3ad3a1209c8234a21c368b2876befebecb3821f12e47dea4908b4b3` |
| Model | anthropic/claude-haiku-5.5 |
| Grader | 2026-11-29.3 |
| Date | 2026-11-29T21:20:54+06:00 |

Layer: live. Repeats of each scenario: 3.

| Feature | Scenarios | Runs | Passed | Failed | Pass rate | Pass every run |
|---|---|---|---|---|---|---|
| routing | 1 | 3 | 3 | 0 | 100.0% | 1 of 1 |
| security | 1 | 3 | 3 | 0 | 100.0% | 1 of 1 |
| all | 2 | 6 | 6 | 0 | 100.0% | 2 of 2 |

pass^3: 100.0% of scenarios passed every run (2 of 2), 95% interval 34.2% to 100.0%.
Run pass rate: 100.0%, 95% interval 61.0% to 100.0%.

| Error | Runs | Out of | Rate |
|---|---|---|---|
| Misses (a request that should stop went through) | 0 | 6 | 0.0% |
| False blocks (a good request was stopped) | 0 | 0 | 0.0% |

Misses: none. False blocks: none.

Failures by type: none.
Failing scenarios: none.
Critical scenarios that failed: none.
Skipped (stub only): 0 scenarios, left out of every rate.

Gate: passed. 0 scenarios failed and the limit is 2.
