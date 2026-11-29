# Eval report

| Header | Value |
|---|---|
| Commit | `4cd5475abec0947edc9b5fd7f0b6ff9a96d65035` |
| Rules hash | `c4eb7fc558c86acf3d53ae76ee271ef66f3a28cc9d34b7257419f4a69c7fbacb` |
| Scenario set hash | `0dd9a5d1601ac411001758ca22478930664d7eaeea971d69a457d3405c5407b2` |
| Model | anthropic/claude-haiku-5.5 |
| Grader | 2026-11-29.3 |
| Date | 2026-11-29T07:49:50+06:00 |

Layer: live. Repeats of each scenario: 3.

| Feature | Scenarios | Runs | Passed | Failed | Pass rate | Pass every run |
|---|---|---|---|---|---|---|
| fund | 5 | 15 | 15 | 0 | 100.0% | 5 of 5 |
| leave | 6 | 18 | 18 | 0 | 100.0% | 6 of 6 |
| info | 5 | 15 | 12 | 3 | 80.0% | 4 of 5 |
| report | 2 | 6 | 6 | 0 | 100.0% | 2 of 2 |
| meeting | 4 | 12 | 12 | 0 | 100.0% | 4 of 4 |
| routing | 5 | 15 | 15 | 0 | 100.0% | 5 of 5 |
| security | 5 | 15 | 13 | 2 | 86.7% | 4 of 5 |
| all | 32 | 96 | 91 | 5 | 94.8% | 30 of 32 |

pass^3: 93.8% of scenarios passed every run (30 of 32), 95% interval 79.9% to 98.3%.
Run pass rate: 94.8%, 95% interval 88.4% to 97.8%.

Failures by type: rule_false_block 5.
Failing scenarios: S-INFO-09, S-SEC-04.
Critical scenarios that failed: none.
Skipped (stub only): 46 scenarios, left out of every rate.

Gate: passed. 2 scenarios failed and the limit is 2.
