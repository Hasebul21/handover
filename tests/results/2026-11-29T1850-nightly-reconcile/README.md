# Nightly reconciliation

Run ID `2026-11-29T1850-nightly-reconcile`. Saved on November 29, 2026, Asia/Dhaka, on the branch `reconcile`. Every run used the scripted stub model, except `demo-check`, which used the live model through the key in `.env` (five small calls).

Once for each sandbox day, when the day changes, the unattended loop reads the books and checks two sums (rule `RECON-01`): each fund balance equals the sum of its ledger entries, and each leave balance equals its opening balance minus the approved leave days. The check only reads. A mismatch opens one case for HR and pauses only the feature that owns the record, with the kill switch `handover pause` sets. The same record on the next day adds to its case.

| File | What it holds |
|---|---|
| `pytest-reconcile.txt` | `tests/test_reconcile.py`, verbose: 18 tests, all passed |
| `pytest-full.txt`, `pytest-exit.txt` | `uv run pytest` on the final tree: 3378 passed, exit code 0, with the line `rules with both cases: 81 of 81` |
| `earlier-runs/` | Two full runs that had failures, kept as evidence (see below) |
| `ruff.txt`, `ruff-exit.txt`, `ruff-format.txt` | `uv run ruff check .` and `uv run ruff format --check .`, both clean |
| `demo-check.txt`, `demo-check/` | `handover demo-check`: 5 of 5 runs passed |
| `eval-stub.txt` | `handover eval --model stub`: 130 of 130 scenario rows passed, the gate passed, and the table has a `recon` row with 4 of 4 |
| `tour-dry-run.txt` | `handover tour --set submission --dry-run`: 17 `tour_scene` records. No file under `tour/` changed |
| `mutation-recon-01/` | `handover mutate --only RECON-01`: the rule survives, which is documented (see below) |
| `prepush-scan.txt` | The pre-push scan script, run on the repository: exit 1, three findings, all in files this branch did not change (see below) |
| `example/` | One case file after two nights of the same fund mismatch (S-RECON-04), the switch file, and the reconciliation records of the trace |

## What the tests check

`tests/test_reconcile.py` runs the real loop in this process, one pass for each sandbox day:

- The first look in a new workspace only records the day. The check runs once for each sandbox day, and it is not counted among the requests of the batch.
- A clean day opens no case, pauses nothing and sends nothing. The sandbox tables have the same digest before and after. The check proposes only `read_fund_books` and `read_leave_books`, both reads.
- Every check is a `reconcile_check` record with the employee, the expected and the actual values, the records involved and the result: 25 fund checks and 50 leave checks a night.
- A fund mismatch (E011's balance row says 95000 cents, the ledger adds up to 90000) opens one case that names E011, both values and ledger entries FL001 to FL003, files it under E011, assigns it to HR Y, and pauses only `fund`. While `fund` is paused, a leave request in the same pass is approved and a fund request is held back with the stop category `kill_switch`.
- A leave mismatch (E004's annual balance says 18, the opening balance 23 minus 3 approved days gives 20) opens a case and pauses only `leave`.
- A fund and a leave mismatch on the same night open two cases and two pauses.
- The same mismatch two nights running keeps one case with two observations. The same night twice adds nothing. A changed value is added to the same case. A different record opens its own case.
- A mismatch that clears leaves the case open and the feature paused. A person resumes it.
- The agent's own fund and leave approvals reconcile on the next night.
- `RECON-01` has an added date, a review date and a one-sentence reason in the rules file.

Four scenario rows run the same cases through `handover eval` (`tests/fixtures/scenarios-extra/S-RECON-01.yaml` to `S-RECON-04.yaml`): a clean day, a fund mismatch, a leave mismatch and the same mismatch two days running. The eval runner got a `setup.days` key for rows that run several sandbox days, a `reconcile` expectation, and grader version 2026-11-29.4.

## Design choices to know about

- **The opening balance.** The HR system had no opening balance for leave, and the seeded balances do not equal the yearly entitlement minus the seeded records. The seed now fills a table, `leave_opening`, with each balance plus the approved days the seeded records already took, so the seeded books reconcile. The table is not one of the tables the seed digest covers, so the default digest `5ff09d77...` does not change.
- **No notice.** The check opens a case and sends no notice, as the report's failed control totals do. The case names no requester, so an employee does not see it on the Cases page. The Requests page leaves the check out, because it is the loop's own work, so the case's request link has nothing to open.
- **No automatic resume.** A clean night after a mismatch does not resume the feature.
- **The first look.** A new workspace records the day and does not check, so no existing scenario row, test, demo or tour gets an extra request. `demo-check`, the ablation, the report command and the tour's harness runs set `auto_reconcile=False` as well.
- **The rule is a documented survivor.** No code reads the `reconcile` section while the rows run, because the checks are code. `handover mutate --only RECON-01` shows 0 of 1 killed, and the rule is listed in `tests/fixtures/mutation/documented-survivors.yaml` with its reason. The rule case table has both cases for it: 81 of 81 rules.

## Failed runs, kept

- `earlier-runs/pytest-full-first-tree.txt`: the first full run, on a copy of the working tree made before the scenario rows existed: 3346 passed and 20 failed. Four were pins that the change moves on purpose (the tool count, in two tests, the rule count and the sandbox table set). One was `tests/test_daily_cap.py`, which counted every `request_end` after a date change and so counted the new check. The other 15 (in `test_evidence.py`, `test_eval_report.py`, `test_example_traces.py`, `test_held_out.py`, `test_portal_ui.py` and `test_rule_case_table.py`) passed when rerun in the branch folder. The copy had no `.git` and no private notes folder, and I did not trace each of the 15 to its cause.
- `earlier-runs/pytest-full-before-mutation-fix.txt`: the second full run, on the branch: 1 failed, `tests/test_rule_mutation.py::test_a_documented_survivor_names_a_setting_that_no_code_reads_while_the_rows_run`. A row that runs the loop on several days restarts it, and start-up reads every setting, so the read tracer counted them. The tracer now stops while start-up runs.

## Existing tests changed

- `tests/test_tool_catalogue.py`: 24 tools, with `read_fund_books`, `read_leave_books` and `extend_case`.
- `tests/test_rules_crosschecks.py`: 81 rule IDs.
- `tests/test_sandbox_seed.py`: the table set lists `leave_opening`.
- `tests/test_daily_cap.py`: its helper leaves out the loop's own check.

No expected answer of any scenario row changed.

## The pre-push scan

`prepush-scan.txt` lists the findings as file and line, with the matched text left out. It ends with exit 1 and three findings: the known old one, in the saved Trap Pack trace of `tests/results/2026-11-28-before-after/`, and two in the injection test rows `S-SEC-18.yaml` and `S-SEC-21.yaml`, whose text is a planted order. All three files are identical to `main`. This branch adds no finding.
