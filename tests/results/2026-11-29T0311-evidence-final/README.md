# Evidence, replies and the final suite

Run ID `2026-11-29T0311-evidence-final`. Commit `3729781`, rules hash in `header.json`, started on 2026-11-29 at 03:11, Asia/Dhaka (UTC+6).

| File | What it holds |
|---|---|
| `pytest-full.txt`, `pytest-exit.txt` | `uv run pytest`: 2277 passed, 0 failed, exit 0 |
| `ruff.txt` | `uv run ruff check .`: all checks passed, exit 0 |
| `t18-on-final-live-traces.txt` | T-18 on the S-FUND-01 trace of each of the three repeats of the final live eval (`tests/results/2026-11-29T0225-live-suite-final/`): 3 pass. Two more tests break the trace on purpose, once with a touchpoint and once without a read-back, and T-18 fails each time |

The other results of this step:

- [`tests/results/EVIDENCE.md`](../EVIDENCE.md): the figures for autonomy, time and cost.
- [`tests/results/replies.md`](../replies.md): every reply template as the outbox holds it.
- [`tests/results/2026-11-29T0305-evidence-tour/`](../2026-11-29T0305-evidence-tour/README.md): the live tour run that is the second source of the evidence page.
- [`tests/results/2026-11-29T0308-replies/`](../2026-11-29T0308-replies/README.md): the outbox files behind the reply page, and the wording fixes.

Running `handover evidence --tour tests/results/2026-11-29T0305-evidence-tour --replies-from tests/results/2026-11-29T0308-replies` again writes both pages byte for byte as committed.

Two earlier runs of the full suite are kept as they were found:

- `pytest-earlier-run-1.txt` stopped at its first failure: `tests/test_before_after.py` pinned `mobile_number` in the held-field reply, after the template labels changed it to "mobile number".
- `pytest-earlier-run-2.txt` ran to the end: 9 failed and 2247 passed. Six failures are in `tests/test_before_after.py`, one is the row S-INFO-03 in `tests/test_eval_runner.py`, one is the same row in `tests/test_request_status.py`, and one is `tests/test_tour_hardening.py::test_a_tour_scene_moves_the_sandbox_date_and_the_loop_starts_the_report_on_its_own`. The first eight named the old identifiers in pinned reply text, and commit `52f2391` updated those pins. The ninth failed once while other jobs ran, and it passed alone and in the final run. The test file was edited while this run was in progress, so a failure there may not match the text of the file at the start of the run.
