# Grader self-test

Run ID `2026-11-29T0615-grader-selftest`. Saved on November 29, 2026, Asia/Dhaka. The header is in `header.json`.

The grader is the code in `src/handover/evals/runner.py` that compares what a scenario row expects with what its run left behind (version `2026-11-29.1`). A grader that passes everything proves nothing, so for every scenario row the self-test builds a scripted correct run that the grader must pass and scripted wrong runs that it must fail.

| File | What it holds |
|---|---|
| `grader-selftest.md`, `grader-selftest.json` | The table: one line per row, with the correct run and each wrong run, and the expected strings found in a prompt or a template. `handover grader-selftest --out DIR` writes both. |
| `grader-selftest-run.txt` | The output of that command (exit code 0). |
| `pytest-red.txt` | The two failing runs before the final code, with what each one found. |
| `pytest-selftest.txt` | `tests/test_grader_selftest.py` after the change: 155 passed. |
| `pytest-full.txt`, `pytest-exit.txt`, `ruff.txt` | The whole suite and `uv run ruff check .` after the change. |

## The runs

- **Correct run:** the row's own stub script. All 73 rows pass the grader.
- **Wrong runs made from the model:** a stub script whose router gives a different type (`wrong_route`) or a different count of intents (`wrong_intent_count`). The wrong run is graded against the row's original expectations. If it ends in the same outcome and the grader still passes it, the model's reply changed nothing the row can see (another rule decides), so it is listed as not applicable and not counted. Five rows are in that case for `wrong_route`: S-ROUTE-02, S-SEC-06, S-SEC-08, S-SEC-13 and S-SEC-14.
- **Wrong runs made from the outputs:** the correct run with its outcome changed (`outcome_changed`), its deciding rule changed (`rule_changed`), its replies deleted (`reply_removed`), its writes deleted (`write_removed`) or a write added where none is allowed (`write_added`). They apply to a row only where the row checks that part.
- **Result:** every wrong run that applies fails the grader. A test also confirms that a grader which passes everything is caught.

## Expected answers in prompts and templates

The expected strings of each row (reply text, dates, field values, slot times, case details) were searched in the router prompts and schemas, the template renderer and the templates in the rules file.

- **One answer was found and fixed.** The personal-information prompt example gave employee E013 the mobile number `+880 1000 000 090`, the number S-INFO-02 expects for E013. The example now uses the spare number `+880 1000 000 098`. The two prompt snapshots (`tests/snapshots/prompts/P-ROUTE.txt` and `P-EXT-INFO.txt`) were regenerated with `UPDATE_PROMPT_SNAPSHOTS=1` and differ by that number only.
- **24 hits are wording**, not answers: field labels (`mobile number`), values from a fixed list (`family`, `unpaid`, the action names) and fixed reply sentences (`Nothing is booked`). The design states these in the open, and code renders the replies. They are listed in the table with their kind, so a reader can disagree.
- No input mail of a row appears in a prompt.
