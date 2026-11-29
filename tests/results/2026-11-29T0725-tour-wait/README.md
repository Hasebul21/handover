# Tour date move: an explicit wait

Run ID `2026-11-29T0725-tour-wait`. Saved on November 29, 2026, Asia/Dhaka. The header is in `header.json`.

`tests/test_tour_hardening.py::test_a_tour_scene_moves_the_sandbox_date_and_the_loop_starts_the_report_on_its_own` failed once under load with `KeyError: last_success_month`, and passed alone. This folder holds the result of the fix.

| File | What it holds |
|---|---|
| `twenty-runs.txt` | The same test run 20 times in a row, one `pytest` process each, while the rule mutation test ran on 4 other processes. Each line is one run. The last line is `passed 20 of 20`. |

## The cause

I did not reproduce the failure, so this is the cause the code shows and not one I caught on camera. It has two parts.

- **A date moved too early.** The loop's first look at the sandbox date in a new workspace only records the month. The scene `advance_date` moved the date as soon as the loop held its lock, which is before that first look. A slow start under load puts the move first. Then the new month is the first month the loop sees, and it starts no report (`src/handover/agent/loop.py`, the `cursor is None` branch of the scheduled report).
- **A wait that gave up in silence.** The scene then waited for a changed run ID, stopped after 120 seconds with no error and went on, so the missing report showed up later as a missing heartbeat key in the test.

## The change

`advance_date` now waits for two named conditions and fails with an error that says what it waited for:

1. The loop has looked at the date once (the report cursor is set). Only then does the scene move the date.
2. The heartbeat names a new success for the month that ended. The old run ID is read before the move, so a loop that finishes fast cannot hide the change.

If the loop stops, or the time (120 seconds) runs out, the scene ends with a `TourError` that names the condition. Six new tests in `tests/test_tour_hardening.py` drive these waits with a fake clock and fake heartbeat: the date is not moved before the first look, a wait for the first look ends with an error, a report that never finishes ends with an error, a stopped loop ends at once, a report that finished before the wait began is still seen, and an old success for the same month does not end the wait.
