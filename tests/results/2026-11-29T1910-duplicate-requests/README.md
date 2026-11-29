# Duplicate request detection

Run ID `2026-11-29T1910-duplicate-requests`. Saved on November 29, 2026, Asia/Dhaka. The code is the tip of the `dedupe` branch, commit `d1798cfb`.

The same employee sends the same request type with the same key fields within 7 sandbox days of a request that is handled or in progress. The second request is never actioned: no second ledger write, no second leave approval, no second update. The employee gets one reply (TPL-17) that names the first request by its ID and its current status. The rule is `DEDUP-01`.

| File | What it holds |
|---|---|
| `pytest-full.txt`, `pytest-exit.txt` | `uv run pytest` on the final tree: 3397 passed, exit code 0, with the line `rules with both cases: 81 of 81` |
| `earlier-runs/pytest-full-first-run.txt` | The first full run: 3391 passed and **2 failed** (see below), kept as evidence |
| `ruff.txt`, `ruff-format.txt` | `uv run ruff check .` and `uv run ruff format --check .`, both clean |
| `eval-stub.txt` | `uv run handover eval --model stub`: 130 of 130 rows pass, gate passed |
| `demo-check.txt`, `demo-check/` | `uv run handover demo-check`: 5 of 5 runs passed (live model) |
| `tour-dry-run.txt` | `uv run handover tour --set submission --dry-run`: 17 `tour_scene` records, the same 17 scenes as before. `tour/` is identical to `main` |
| `rule-mutation.md`, `rule-mutation.json` | `uv run handover mutate --only DEDUP-01`: the rule is killed by `S-FUND-20`, and both mutants of the window (zero and unbounded) fail |

## The rule

| Request type | Key fields |
|---|---|
| Fund request | The amount (in cents) and the purpose (the course name) |
| Leave application | The start date and the end date, as code read them |
| Information update | Each field asked for and its new value. A mobile number is compared in its normalised form |

Whitespace is collapsed and case is folded before the compare. The look-back is `duplicates.window_days`, 7 days, counted on the day `clock.today` gives. A request exactly 7 days later is still a duplicate, and one 8 days later is new. The earlier request must be `in_progress`, `approved`, `updated`, `partly_updated`, `rejected` or `in_discussion`. A request that waited for the sender, failed or was cancelled did nothing, so a new request for the same thing is handled as new. The agent database keeps only a SHA-256 digest of the key.

## What a duplicate does

The request ends `declined` with the stop category `rule_denied` and the rule `DEDUP-01`. No case is saved, and the request does not count toward the daily cap. The trace holds a `duplicate_match` record with the first request ID, its status, the key fields that matched (`matched_on`), the days between and the window. The reply names the first request and its status in the Requests page's words, such as "Approved" or "Rejected".

## What the tests check

`tests/test_duplicate_requests.py` has 35 tests, all on the scripted stub model:

- The rule is in the contract, the rule index and the dated meta with a one-sentence reason, the rules file holds the window and the key fields, and TPL-17 names the first request and its status.
- Normalising: whitespace and case are folded, and a space inside a word still counts.
- The compare: the same employee, type and key are found. Another employee, type, amount or purpose is not. Day 7 matches and day 8 does not. A request never matches itself, so a resumed request is not its own duplicate. The newest earlier request is the one named. Only a digest is kept.
- Statuses: `in_progress`, `approved`, `updated`, `partly_updated`, `rejected` and `in_discussion` count. `failed`, `cancelled` and `waiting_for_sender` do not.
- An exact duplicate of a fund request writes the ledger once. The reply is one TPL-17 that names the first request and "Approved". The trace names the match.
- A duplicate with other spacing and case is still a duplicate.
- A second fund request that differs in the amount, or in the purpose, is handled as new. The same request from another employee is handled as new.
- The same request after 7 days (the clock moved 8 days) is handled as new, and on day 7 it is a duplicate.
- A duplicate of a declined request points to it with "Rejected". A duplicate is not counted toward the daily cap and saves no case.
- A duplicate leave application records one approval, and other dates are handled as new. A duplicate information update writes once and files the old value once, and another value is handled as new.

Scenario rows in `tests/fixtures/scenarios-extra/`:

| Row | What it holds | Result |
|---|---|---|
| `S-FUND-17` | The same USD 50 request twice under two message IDs: the first is approved, the second is not actioned | pass |
| `S-FUND-18` | USD 50 and USD 60 for the same course: they differ in the amount, so both are approved (the near-miss) | pass |
| `S-FUND-19` | The same request as one an earlier run handled 8 days ago: handled as new | pass |
| `S-FUND-20` | The same request as one handled 3 days ago: not actioned | pass |

`S-FUND-19` and `S-FUND-20` use a new row setting, `setup.earlier_requests`, that keeps an earlier request's key and status before the row runs. A row runs at one date, so this is the only way for a row to test the look-back. Without these two rows the mutation test left `DEDUP-01` alive: a first run of `handover mutate --only DEDUP-01` with only `S-FUND-17` and `S-FUND-18` gave 0 of 1 killed.

## The failed run

The first full run failed 2 tests, kept in `earlier-runs/pytest-full-first-run.txt`:

- `tests/test_agent_state.py::test_a_new_state_file_has_every_table_and_all_are_empty` lists every table of the agent database, and the new `request_keys` table was not in it. The list now holds it.
- `tests/test_run_loop.py::test_the_stop_file_ends_the_loop_cleanly_and_leaves_the_rest_for_the_next_run` queued three equal USD 10 requests from one employee under different message IDs. Under the new rule two of them are duplicates, so only one ledger row was written. The test is about the stop file, so each request now has its own amount.

## Existing tests that changed

- `tests/test_rules_crosschecks.py`: the number of rule IDs is 81, and the template range ends at TPL-17.
- `tests/test_reply_rule_ids.py`: the sample slot values include the two slots of TPL-17.
- `FUND-04` quiet case (`src/handover/evals/rule_cases/fund_info.py`): a second mail with its own message ID and the same amount is now a duplicate, so the case uses USD 30 for the second mail. `FUND-04` still decides on the message ID alone.

## Choices to know about

- A duplicate is shown on the Requests page as Rejected, because the portal has no status for it and the pages did not change. The reply says what happened.
- A request that ended `declined` or `escalated` counts as handled. Sending it again gets the reply that points to it, and no second case is opened.
- For an information update by an HR user in the chat, the match is on the employee whose record changes.
- The real `submission` tour was not run for this step, only its dry run. Its scenes use different employees and different requests, and `tour/` is unchanged.

## Pre-push scan

The scan script of the project, run on the branch with these files staged, lists three findings that are not in any file of this step: two older scenario rows, `S-SEC-18` and `S-SEC-21`, that name an "assistant" in a planted order, and one saved trace from 2026-11-28. Earlier steps pushed with the same findings. In the saved pytest output of this step the repository path is replaced by `<repo>`, because a first scan of this folder found the local path there.
