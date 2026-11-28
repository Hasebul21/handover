# The report heartbeat on the Reports page

Run ID `2026-11-29T0020-report-heartbeat`. Saved on November 28, 2026, Asia/Dhaka. The scripted stub model makes the agent's decisions; `handover run --once --model stub` made the scheduled runs.

The loop keeps a heartbeat in the report store: when it last checked for a scheduled report, and the last successful scheduled run. `handover run` printed it before. The Reports page now shows it as one line.

| File | What it holds |
|---|---|
| `pytest-red.txt` | The new tests before the change: a collection error for `tests/test_report_heartbeat.py` and one failure in `tests/test_portal_ui.py`. |
| `pytest-green.txt` | The same tests after: 12 passed. |
| `pytest-full.txt` | The whole suite. |

## What was checked

- **Read model.** `report_heartbeat` gives the time of the last check, and the run ID and month of the last successful scheduled run, in both states: a scheduled run, and none yet. With none yet, the line reads "report heartbeat: no successful scheduled report run yet (last check ...)", the words `handover run` prints. The run ID links to `/api/portal/runs/RUN_ID/trace` on the Safety page.
- **Same values.** After a scheduled run, the line on the page is character for character the line `handover run` printed, and the run ID, month and time match the report store.
- **Route.** `GET /api/portal/reports/heartbeat` is the only new route. It is for HR users (403 for an employee) and a `POST`, `PUT`, `PATCH` or `DELETE` to it fails.
- **Live feed.** The feed sends a `heartbeat` event to an HR connection when the heartbeat changes, and none when it does not. When the sandbox date moves from November 30 to December 1 and `handover run` starts the November report, the feed carries the new line. An employee connection never gets it.
- **Page.** The Reports page has one `heartbeat-line` element, bound as text, with the run ID as a link that opens the trace on the Safety page. It listens for the `heartbeat` event. The Orca browser check of this line is saved with the tour fixes.
