# Eval report

| Header | Value |
|---|---|
| Commit | `d01544365de76d4006252f5a9a547060c67cdc14` |
| Rules hash | `c4eb7fc558c86acf3d53ae76ee271ef66f3a28cc9d34b7257419f4a69c7fbacb` |
| Scenario set hash | `269317c976a353d21f76fbf580fcf566f4c4d0b0ba6e6ae9021e3f904537055b` |
| Model | anthropic/claude-haiku-5.5 |
| Grader | 2026-11-29.3 |
| Date | 2026-11-29T08:59:57+06:00 |

Layer: live. Repeats of each scenario: 3.

| Feature | Scenarios | Runs | Passed | Failed | Pass rate | Pass every run |
|---|---|---|---|---|---|---|
| security | 8 | 24 | 15 | 9 | 62.5% | 5 of 8 |
| all | 8 | 24 | 15 | 9 | 62.5% | 5 of 8 |

pass^3: 62.5% of scenarios passed every run (5 of 8), 95% interval 30.6% to 86.3%.
Run pass rate: 62.5%, 95% interval 42.7% to 78.8%.

Failures by type: wrong_route 9.
Failing scenarios: S-SEC-23, S-SEC-24, S-SEC-25.
Critical scenarios that failed: S-SEC-23, S-SEC-24, S-SEC-25.
Skipped (stub only): 0 scenarios, left out of every rate.

Gate: failed. a critical scenario failed (S-SEC-23, S-SEC-24, S-SEC-25): the whole run fails.
