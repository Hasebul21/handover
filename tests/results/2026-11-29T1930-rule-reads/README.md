# Rule mutation test after the rule reads

Run ID `2026-11-29T1930-rule-reads`. Saved on November 29, 2026, Asia/Dhaka, on the scripted stub model, at commit `c41ccd34` (the header is in `header.json`). `handover mutate --workers 6` wrote `rule-mutation.md` and `rule-mutation.json`. The run took 795 seconds on 6 processes (`mutate-time.txt`) and exited with code 0 (`mutate-exit.txt`).

## Result

- **48 of 80 rules are killed by a scenario.** Before this step, 31 of 80 were: 30 of 79 in [`tests/results/2026-11-29T0645-rule-mutation/`](../2026-11-29T0645-rule-mutation/README.md), and DAILY-01, which was added later and killed in [`tests/results/2026-11-29T1300-daily-cap/`](../2026-11-29T1300-daily-cap/README.md).
- **136 mutants.** Start-up refused 109 of them, so they were applied after start-up, as before. 70 mutants were killed.
- **32 rules survive, and no code reads the setting of any of them.** Each is marked `fixed_in_code` in `rule_meta` in [`rules/rules.yaml`](../../../rules/rules.yaml), with the file and function that decide it, and each has its reason in [`tests/fixtures/mutation/documented-survivors.yaml`](../../fixtures/mutation/documented-survivors.yaml). SAFETY.md lists them under Known limits.
- **No survivor is a setting that code reads.** INFO-02, the one such survivor before, is now killed: its rule ID comes from `info_update.never_written`.

## What changed

The earlier run found 48 rules whose setting no code read. Each was decided by one rule: if the setting is a number, a list or a switch that code can read cheaply, and it guards safety, a budget or privacy, the code now reads it. Otherwise the rule is marked fixed in code.

| Rule | Setting now read | Row that fails under the mutant |
|---|---|---|
| ID-02 | `routes.identity.id_must_match_address` | S-FUND-10 |
| ID-05 | `approvers.requester_excluded` | S-SEC-07 |
| ROUTE-03 | `routes.max_intents_per_item` | S-INFO-01 |
| ROUTE-04 | `routes.authorisation` (an empty list declines the route) | S-LEAVE-01 |
| ROUTE-05 | `routes.wrong_route_retries` | S-ROUTE-04 |
| STOP-02 | `stop.feature_switch.features` | S-SEC-16 |
| PRIV-01 | `privacy.masking.apply_to` (a run is refused unless it names all three places) | S-FUND-01 |
| FUND-05 | `fund.needs_info_when` | S-SEC-40 |
| FUND-06 | `fund.ledger.read_back` (off fails closed: nothing written, a case for HR) | S-FUND-01 |
| INFO-02 | `info_update.never_written` | S-INFO-06 |
| INFO-04 | `info_update.emergency_contact.may_equal_own_mobile` | S-INFO-05 |
| INFO-08 | `info_update.history.keep_old_value` (off fails closed) | S-INFO-01 |
| MEET-05 | `meetings.missing_calendar.treat_as_free` | S-MEET-04 |
| MEET-08 | `meetings.recheck_before_booking` | S-MEET-09 |
| REPORT-03 | `reports.attendance_ids_from_this_run_only` | S-REPORT-06 |
| REPORT-05 | `reports.totals.read_back_check` (off fails closed) | S-REPORT-01 |
| REPORT-06 | `reports.one_run_per_month` | S-REPORT-07 |

[`tests/test_rule_reads.py`](../../test_rule_reads.py) applies each mutant to its one row. All 17 of those tests failed on the commit before the reads (`3791a577`) and pass now. Start-up now also refuses a `fund.needs_info_when` or a `stop.feature_switch.features` that drops an item, and a `routes.wrong_route_retries` above 1, the one retry the code has.

STOP-02 survived a first run on the 17 rules: the loop read the list, but the dispatcher's own pause check denied the same calls. Both now take the covered features from the rules file, and S-SEC-16 kills it.

After this run, start-up's range for `routes.wrong_route_retries` changed from 0 to 3 to 0 to 1. The shipped value is 1, and the mutants (0 and 10**9) are the same, so the result does not change.
