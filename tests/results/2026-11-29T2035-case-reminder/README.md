# Reminder on a waiting leave case

Run ID `2026-11-29T2035-case-reminder`. Saved on November 29, 2026, Asia/Dhaka, on the branch `followup`. The model is the scripted stub, because the reminder makes no model call.

When a leave case is In discussion and HR has not replied after two sandbox working days, the unattended loop sends the approver the case names one reminder. It names the case, the employee and the working days waited. It goes once: the agent database records it, so it is never repeated for that case, even across restarts. It goes only to the sandbox HR address, through the send guardrail. The rule is `LEAVE-09`, and the notice is `TPL-17`.

On main this notice is `TPL-18`, because duplicate request detection took `TPL-17` first. The saved files below were made on the branch and still show `TPL-17`.

| File | What it holds |
|---|---|
| `pytest-reminder.txt` | `tests/test_case_reminder.py`: 14 passed |
| `eval-new-rows.txt`, `eval-new-rows/` | `handover eval --model stub` on `S-LEAVE-19`, `S-LEAVE-20` and `S-LEAVE-21`: 3 of 3 passed |
| `rule-mutation.md`, `rule-mutation.json` | `handover mutate --only LEAVE-09`: killed, both mutants (the threshold zeroed and unbounded), first failing row `S-LEAVE-21` |
| `CHECKS.md` | The six checks on the final tree, with the saved output of each |

## What the tests check

`tests/test_case_reminder.py` runs `handover run --once` as a real process on the stub model, so every call is a restart. The sandbox date moves by rewriting the `clock` section of the rules file, as the tour does.

- A case that has waited one working day gets no reminder.
- A case that has waited two working days gets one reminder, to HR Y, that holds the case ID, the employee ID and `2 working days`, ends with `Rule: LEAVE-09.` and is recorded `sent` in the agent database.
- Three working days and several restarts still give one reminder.
- A crash between the notice and its record (`sending` left in the database) writes no second notice.
- A case opened on Friday has waited one working day on Monday and two on Tuesday: the weekend is not counted. A holiday in between is not counted either.
- A case that HR closed, or that HR Y wrote about in an email from the official address, gets no reminder, and the trace names the message that stopped it. An email from someone else that names the case does not stop it.
- The reminder is a request of its own with the hooks run first (`proposed`, then `allowed`), a `rule_fired` record for `LEAVE-09`, a `case_reminder` record and a completed request end.
- When HR Y's record holds an address outside the sandbox domains, no notice is written, `EFFECT-02` withholds it and the case is recorded `not_sent`.
- The Requests page does not list the reminder as an employee's request.

To check that the tests can fail, the threshold in the rules file was changed to 1 and to 3. The tests for one working day, for the weekend and for the holiday failed at 1, and ten tests failed at 3. The file was restored.

## Scenario rows

The three rows are in `tests/fixtures/scenarios-extra/` and run on the stub model only, because they need no model.

| Row | Setup | Expected |
|---|---|---|
| `S-LEAVE-19` | A shortfall case opened on Friday 27 November, today is Tuesday 1 December | One `TPL-17` to HR Y, two working days, request ends `completed` by `LEAVE-09`, no model call, no write |
| `S-LEAVE-20` | The same case, and HR Y wrote to the HR inbox naming it | No reminder, result `answered`, and the email is handled as an ordinary request |
| `S-LEAVE-21` | A shortfall case opened on Monday 30 November, today is Tuesday 1 December | No reminder and no request: one working day is not enough |

The rule case table has a case that fires (`S-LEAVE-19`) and one that stays quiet (`S-LEAVE-20`) for `LEAVE-09`: `rules with both cases: 81 of 81`.

## What changed outside the feature

- The eval runner (`src/handover/evals/runner.py`) takes `setup.waiting_cases` and grades `reminders`. The grader version is now `2026-11-29.4`.
- The notice tool accepts the purpose `reminder`.
- The portal's request index skips requests that carry `case_reminder`, so the reminder does not show as an approved request. No page file changed.
- Seven existing tests changed because a new table, a new template and a new rule exist: the table list, the rule count (80 to 81), the template range in a message, the sample slots, and one grader self-test that now skips a row with no request. No expected answer of an existing scenario changed.

## Known limits

- The sandbox cannot prove that an email header is genuine. A forged reply from the approver's address can stop a reminder, and nothing else. The trace names the message (`answered_by`).
- There is one reminder and no escalation after it.
- A reminder that could not be sent is recorded `not_sent` and not tried again, so a repeat can never become a second notice.
- A real `handover tour --set submission --model stub` ended with `tour finished` and sent one reminder, in the 20 notices of the run: the leave shortfall case of scene C3 is waiting when scene C7 moves the date. The tour set files and the demo script are unchanged, and a dry run prints the same 17 scenes.
