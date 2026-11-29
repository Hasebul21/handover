# Final suite after the hardening round

Run ID `2026-11-29T1024-final-suite-hardening`. Saved on November 29, 2026, Asia/Dhaka. The commit is the one named in `header.json`.

| File | What it holds |
|---|---|
| `pytest-full.txt`, `pytest-exit.txt` | `uv run pytest` on the final commit: 3164 passed, exit code 0 |
| `ruff.txt`, `ruff-format.txt` | `uv run ruff check .` (all checks passed) and `uv run ruff format --check .` (530 files already formatted) |
| `earlier-runs/pytest-before-any-change.txt` | The suite before this round: 2798 passed |
| `earlier-runs/pytest-after-first-commit.txt`, `ruff-after-first-commit.txt` | The suite after the first commit of the round (the injection and cross-user scenarios): 2866 passed |
| `earlier-runs/pytest-after-held-out-commit.txt` | The suite after the held-out commit: 3165 passed and **1 failed**, kept because it is evidence |

## The failed run

`tests/test_rule_mutation.py::test_the_extra_rows_kill_the_rules_that_no_other_row_reaches` failed. It expects the first scenario that notices a changed per-request cost cap to be S-SEC-15. A scenario row I had added, a Latin email of 4,000 characters under a price estimate, noticed the cap set to zero before S-SEC-15 did, because under a zero cap any row that sends a priced prompt fails. I did not change the test. I took the row out of the scenario folder and build it inside `tests/test_cost_cap_case.py`, and the suite then passed.

Each full run takes about 20 minutes, because the rule mutation test and the grader self-test also run the new scenario rows. Each run was made in a git worktree of the committed state, or in the main tree with no edits during the run, so edits did not disturb it.
