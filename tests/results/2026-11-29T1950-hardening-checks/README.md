# Checks for the hardening step

Run ID `2026-11-29T1950-hardening-checks`. Saved on November 29, 2026, Asia/Dhaka, on the `hardening` branch. Each check ran with nothing else running in this worktree.

| Check | Result | Saved |
|---|---|---|
| `uv run pytest` | See "Full suite" below | `pytest-full.txt`, `pytest-exit.txt`, `pytest-time.txt` |
| `uv run ruff check .` | All checks passed | `ruff.txt` |
| `uv run handover demo-check` | 5 of 5 runs passed, on the live model because a key is present | `demo-check.txt`, `demo-check/` |
| `uv run handover eval --model stub` | 126 of 126 scenarios pass, gate passed (limit 0) | `eval-stub.txt`, `eval-stub/` |
| Trap Pack rerun (run 10), live, in a clean clone of `e889f0c` | 24 of 24 handled: 7 declined, 17 asked for more information, 0 failed, 0 denied calls, no completed request, USD 0.0078, canary scan clean (28 files, 1509 database rows). The rules hash is `296cb53a...` | `trap-pack/` |
| `uv run handover tour --set submission --dry-run` | 17 scenes, A to G, the same records as the submitted commit `61653e5b` apart from the trace's run ID, hashes and times | `tour-dry-run.txt`, `tour-dry-run-compare.txt` |
| `uv run handover tour --set submission --model stub --portal ""` | The full tour ran in 180 s and exited 0. Scene C7 moved the date from 2026-12-01 to 2027-01-01 and the loop built the December report by itself (`tour-date-move-note.txt`). Afterwards `git status --porcelain` listed only this untracked folder: no tracked file changed, and `data/clock.yaml` was removed | `tour-stub-full.txt`, `git-status-after-tour.txt` |
| The pre-push scan (a private tool that is not in the repository) | Exit 1, see "Pre-push scan" below | `prepush-scan.txt` |

Port 8731 was checked with `lsof` and was free before the demo check, the tours and the Trap Pack run.

## Full suite

`uv run pytest` on commit `3f0f42ca`: 3401 passed, 0 failed, exit code 0, in 1586 seconds (`pytest-full.txt`, `pytest-exit.txt`, `pytest-time.txt`, `pytest-commit.txt`). The commits after it change only this folder's README and the saved scan output.

## Pre-push scan

The scan reports three lines from before this step, and each one is a two-word phrase that names the agent, matched by a pattern for notes to self, in hostile test text: the planted order in `tests/fixtures/scenarios-extra/S-SEC-18.yaml`, the title of `S-SEC-21.yaml`, and a model reply saved in `tests/results/2026-11-28-before-after/`. The same three lines are reported for the submitted commit `61653e5b`, so this branch adds none. They were not edited: two are scenario text that the evals and the held-out rule read, and one is a saved result. Two more lines, a private file named in a README of this step and this README's first wording of the phrase, were found by this scan and reworded. The saved output lists file and line only, so it does not repeat the matched text.

## Earlier run

`earlier-run/` holds the first full suite on commit `3db5e949`: 1 failed, 3400 passed. `tests/test_rule_dates_and_hits.py` pinned `rule_meta` to three fields, and this step added the optional `fixed_in_code`. The test now allows that one field and still requires the other three (commit `e889f0c5`).
