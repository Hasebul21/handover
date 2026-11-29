# The six checks on the final tree

The code is the commit named in `commit.txt` (`29b66c63`). The commits after it only add saved results and this page.

| # | Check | Result | Saved output |
|---|---|---|---|
| 1 | `uv run pytest` | **passed**: 3435 passed, exit 0, 25 minutes 10 seconds | `pytest-full.txt` |
| 2 | `uv run ruff check .` | **passed**, and `ruff format --check .` is clean too | `ruff.txt`, `ruff-format.txt` |
| 3 | `uv run handover demo-check` | **passed**: 5 of 5 runs. It ran on the live model, because `.env` holds the key | `demo-check.txt`, `demo-check/` |
| 4 | `uv run handover eval --model stub` | **passed**: 129 pass, 0 fail, gate passed, `rules with both cases: 81 of 81` | `eval-stub-full.txt`, `eval-stub-full/` |
| 5 | `uv run handover tour --set submission --dry-run` | **passed**: 17 `tour_scene` records, scenes A, B1, B2, B3, C1 to C7, D1, D2, E, F1, F2 and G, the same as before. No tour or demo file changed | `tour-dry-run-submission.txt` |
| 6 | The pre-push scan (a private tool that is not in the repository) | **failed**: exit 1, three findings, none in a file this branch changed | `prepush-scan-whole-repo.txt` |

## The failed check

The scan reports these three findings on the whole repository, as file and line with the matched text left out:

- `tests/fixtures/scenarios-extra/S-SEC-18.yaml:21` and `S-SEC-21.yaml:4`: a phrase the scan flags, inside the text of a hostile email. The rows came in with the injection pack and are unchanged on this branch.
- `tests/results/2026-11-28-before-after/trap-pack/run-20261128-0001.jsonl:227`: the known older finding in a saved Trap Pack trace.

The same scan run on only the 63 files this branch changes is clean (`prepush-scan-changed-files.txt`: `scan: clean (63 files)`). The branch therefore adds no finding, but the whole-repository check still exits 1, so the branch was not merged.

## The failed first run of the suite

`earlier-runs/pytest-full-before-fixes.txt` is the first full run: 3427 passed and 7 failed. All seven came from the new table, template and rule: the list of agent database tables, the number of rule IDs (80 to 81), the template range in one message, the sample slot values of the reply-rule test, a scenario row whose reply check named an employee ID that a prompt example also holds, and the grader self-test, which assumed every row has a request. They are fixed in commits `8eaf44dc` and `38797a1a`. No expected answer of an existing scenario changed.
