# Grader self-test, all rows

Run ID `2026-11-29T0810-grader-selftest-all-rows`. Saved on November 29, 2026, Asia/Dhaka. The header is in `header.json`.

The first self-test ([`tests/results/2026-11-29T0615-grader-selftest/`](../2026-11-29T0615-grader-selftest/README.md)) covered the 73 scenario rows. Five extra rows were added after it (S-ROUTE-09, S-ROUTE-10, S-SEC-15, S-SEC-16 and S-SEC-17, in `tests/fixtures/scenarios-extra/`), and the grader gained three checks for them (`controls`, `setup.paused_features` and `trace_verified`), and the self-test gained two wrong runs (`trace_tampered`, `setup_removed`). This run covers all 78 rows with the current grader.

| File | What it holds |
|---|---|
| `grader-selftest.md`, `grader-selftest.json` | The table: each row's correct run and its wrong runs, and the expected strings found in a prompt or a template. |
| `grader-selftest-run.txt`, `exit.txt` | What `handover grader-selftest` printed, and its exit code (0). |

Every correct run passes the grader and every wrong run that applies fails it. No expected answer appears in a prompt or a template.
