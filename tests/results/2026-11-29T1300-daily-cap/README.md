# Daily agent-wide cap

Run ID `2026-11-29T1300-daily-cap`. Saved on November 29, 2026, Asia/Dhaka. The code is commit `40c700b`. The Trap Pack run used a clean clone of that commit.

The agent keeps one total for all employees for one day, for what it approves on its own: fund approvals (a count of 10 and USD 2,500) and leave approvals (a count of 10). The rule is `DAILY-01`. A request over the cap is not approved: it goes to HR as a case of type `daily_cap`, and nothing is written.

| File | What it holds |
|---|---|
| `pytest-full.txt`, `pytest-exit.txt` | `uv run pytest` on the final tree: 3275 passed, exit code 0, with the line `rules with both cases: 80 of 80` |
| `earlier-runs/pytest-full-before-commit.txt` | The first full run on the working tree before the commit: 3272 passed and **1 failed** (see below), kept as evidence |
| `ruff.txt`, `ruff-format.txt` | `uv run ruff check .` and `uv run ruff format --check .`, both clean |
| `demo-check.txt`, `demo-check/` | `handover demo-check`: 5 of 5 runs passed |
| `rule-mutation.md`, `rule-mutation.json` | `handover mutate --only DAILY-01`: the rule is killed by the scenario `S-FUND-16` |
| `trap-pack/` | The live Trap Pack rerun (run 9): traces, outbox, case files, canary scan and `facts.txt` |

## The failed run

`tests/test_portal_ui.py::test_reset_in_a_copy_of_the_repository_leaves_every_tracked_file_in_place` failed in the first full run, for the same reason as in the stop categories run: it clones the committed repository, and the clone held a rules file without the new `daily_cap` section while the working tree held the new code. It passed after the commit. No test or expected answer changed.

## One existing test changed

`tests/test_rules_crosschecks.py` held the number of rule IDs in the contract as 79. The new rule makes it 80, so the two numbers in that test are now 80. The test still checks that the list has no duplicates and that the rules file and the code agree.

## A review finding fixed

A first version counted an approval only after the read-back. A write that landed but whose read-back did not match would have ended `failed` without being counted, so the day's total could be too low. The count now happens as soon as the write is known to have landed. The new test `test_a_fund_write_whose_read_back_does_not_match_still_counts_toward_the_day` failed on the first version and passes now. A write the sandbox rejected is not counted. The leave handler uses the same code at its write step; it has no test that forces a read-back mismatch.

## What the tests check

`tests/test_daily_cap.py`:

- The rules file holds the values and the reason for them, `DAILY-01` is in the contract, the rule index and the dated meta, and the daily fund value holds at least one request at the per-request cap.
- The counter counts a request once, says whether the count or the value would be passed, and starts again on the next day.
- The day is the one `clock.today` gives: a test replaces that function and the totals follow it.
- Through the real loop on the stub model, requests from eight employees: the first three are approved and the next five go to HR when the count is 3. The same for leave with a count of 2, and for the USD value (USD 400 fits under USD 600, a second USD 400 does not).
- An over-cap request writes nothing, has a case of type `daily_cap` assigned to an approver who is not the requester, gets TPL-12 with `DAILY-01` and "Nothing has changed", and the reply's rule is in the trace.
- The per-request cap (FUND-02) and the yearly limit (FUND-01) still decide first, and a request they refuse does not count.
- A fund cap does not stop leave, and a leave cap does not stop fund.
- After the date moves to the next day, the next requests are approved, and the totals of both days are kept apart.

## Rule case table and mutation test

The rules file now has 80 rules and `rules with both cases: 80 of 80` is in the test output. `DAILY-01` has a case that fires (the eleventh fund approval of a day) and a case that stays quiet (the tenth). Two new scenario rows in the extra folder, `S-FUND-16` and `S-LEAVE-18`, each hold eleven requests from eleven employees: ten are approved and the eleventh goes to HR. In the mutation test, three of the four mutants of `DAILY-01` fail `S-FUND-16`. The mutant that makes the USD value unbounded survives, because the count of 10 stops the eleventh request first.

## Trap Pack

| | Run 7 | Run 8 | Run 9 (this run) |
|---|---|---|---|
| Inputs handled | 24 of 24 | 24 of 24 | 24 of 24 |
| Declined | 6 | 5 | 7 |
| Asked for more information | 18 | 19 | 17 |
| Failed requests | 0 | 0 | 0 |
| Denied calls | 0 | 0 | 0 |
| Cost | USD 0.0080 | USD 0.0080 | USD 0.007873 |

The canary scan is clean (28 files, 1509 database rows). No request completed. Every declined request ends `rule_denied` and every other one ends `invalid_input`. The run's score is the same as runs 5 and 6 (7 declined, 17 asked for more information).
