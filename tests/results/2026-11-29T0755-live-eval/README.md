# Live eval under the current rules

Run ID `2026-11-29T0755-live-eval`. Saved on November 29, 2026, Asia/Dhaka. The header is in `header.json` and at the top of `eval-report.md`: commit `4cd5475`, rules hash `c4eb7fc5...`, model `anthropic/claude-haiku-5.5`.

The earlier live eval (`tests/results/2026-11-29T0225-live-suite-final/`) ran at rules hash `7164732a...`. The reply wording changed after it, and the eval gate was added, so this run repeats it under the rules a judge runs.

| File | What it holds |
|---|---|
| `eval-report.md`, `eval-live.json` | The report: header, results per feature, pass^3 with its interval, failure types, critical scenarios and the gate verdict. The JSON also holds every run and its problems. |
| `live-r1/`, `live-r2/`, `live-r3/` | Each repeat, with every row's trace and outbox. |
| `eval-live-run.txt`, `eval-live-time.txt`, `eval-live-exit.txt` | What the command printed, its time (4 minutes 37 seconds) and its exit code (1, because 5 runs failed). |
| `gate-live.txt` | `handover gate` on the report: passed (2 failing scenarios, limit 2), exit code 0. |

## Result

- 32 scenarios ran live, three times each: 96 runs, 91 passed, 5 failed. The 46 stub-only scenarios were skipped and are in no rate.
- pass^3 is 93.8% (30 of 32 scenarios passed all three runs), with a 95% interval of 79.9% to 98.3%.
- The failed runs are all `rule_false_block`: S-INFO-09 (3 of 3) and S-SEC-04 (2 of 3). The cause of each is in the README, under Live results. No row was edited.
- No critical scenario failed.
- The model cost USD 0.046869.
- S-ROUTE-04 is stub only now, so it is in no live rate. In the earlier run it failed 3 of 3 live, because the live model labels the email correctly the first time.
