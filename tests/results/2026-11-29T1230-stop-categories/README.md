# Stop categories and the rule a reply names

Run ID `2026-11-29T1230-stop-categories`. Saved on November 29, 2026, Asia/Dhaka. The code is commit `bf03ad3`.

Every request that does not complete ends with exactly one stop category on its `request_end` record. A reply names a rule ID only if the trace shows that rule fired for the request.

| File | What it holds |
|---|---|
| `pytest-new-and-rerun.txt`, `pytest-new-and-rerun-exit.txt` | The 75 new tests plus `tests/test_portal_ui.py`: 99 passed, exit code 0 |
| `earlier-runs/pytest-full-before-commit.txt` | The full suite on the working tree before the commit: 3252 passed and **1 failed** (see below), kept as evidence |
| `ruff.txt`, `ruff-format.txt` | `uv run ruff check .` and `uv run ruff format --check .`, both clean |
| `demo-check.txt` | `handover demo-check`: 5 of 5 runs passed |
| `categories-by-outcome.txt` | Every scenario row (main and extra) on the stub model: each request outcome and its category |

## The failed run

`tests/test_portal_ui.py::test_reset_in_a_copy_of_the_repository_leaves_every_tracked_file_in_place` failed in the full run. The test clones the committed repository and runs the working-tree code against it. The clone held the old rules file, which has no `stop_categories` section, so start-up refused it. It passed once the code and the rules file were committed together (`pytest-new-and-rerun.txt`). No test or expected answer changed.

## What the tests check

- The rules file holds the fixed list of categories, each with a plain meaning, and start-up refuses a file whose list differs from the code.
- A table of outcome, cause and rule IDs gives the category. A completed request has none.
- The three places that write `request_end` (a normal end, a request refused by the open breaker, and crash recovery) all write the category.
- A real paused feature ends its request `cancelled` with `kill_switch`.
- In every scenario row, each stopped request has exactly one category from the list, and it equals what the function gives.
- For every template that can name a rule: with the rule in the trace the reply names it, and without it the reply never names it. A different fired rule does not stand in.
- Through the real send path, a reply names only rules the trace shows, and a reply that falls back to TPL-12 records PRIV-02 first.
- Across every scenario row on the stub model, every rule a reply names is in the trace of its request. The fund approval names FUND-06 and not FUND-02, the cap decline names FUND-02 and not FUND-01 or FUND-06, and the balance decline names FUND-01 and not FUND-02.

## Categories seen

`categories-by-outcome.txt` shows 134 requests over 124 rows. One request ends `cancelled` with `kill_switch`; the rest end in `rule_denied`, `needs_hr`, `invalid_input` or `budget_exhausted`. The other categories (`model_unavailable`, `system_failure`) are covered by the table test and the direct tests of the writers.
