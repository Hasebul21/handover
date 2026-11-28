# Step 2a results: dated rules and rule-hit counts

Saved by `uv run pytest --results-dir tests/results/2026-11-28-step2a` over the rule-date, rule-hit, run summary, monitor and rules cross-check tests. 73 passed. Each test's run IDs and traces are in `results.json` and `traces/`. The model is the scripted stub model.

| Control | Tests | Outcome | Where to look |
|---|---|---|---|
| Every rule has `added`, `reason` and `review_by`. Start-up refuses a file with a missing field and names the rule | 18 in `test_rule_dates_and_hits.py` | passed | `results.json`, tests whose name holds `missing_field`, `no_entry` and `rules_check_command` |
| A rule that fires three times shows 3 hits in the run summary | 1 | passed | trace `test_the_run_summary_lists_the_top_rules_and_every_hit__run-20261128-0001.jsonl`, last line: `EFFECT-01` with 3 hits |
| The monitor prints the top five rules when the run ends | 1 | passed | trace `test_the_monitor_shows_the_top_rules_when_the_run_ends__run-20261128-0001.jsonl` |

A hit is one trace record that names the rule in `rule_ids`. The `arming`, `notice_sent` and `run_summary` records are not counted.
