# Tour and safety-control fixes

Run ID `2026-11-29T0045-tour-fixes`. Saved on November 28, 2026, Asia/Dhaka (UTC+6). The scripted stub model made every decision. The browser was Orca's embedded browser at 1280 by 720, and `handover tour --set submission-plus --model stub` drove the real agent.

Each fix had a test that failed first: `pytest-red-cards.txt` is one of them, and the others are named below. The screenshots in `screenshots/` are the proof on screen.

| Fix | Test | Screenshot |
|---|---|---|
| Reset moves only run-time files, so no tracked file shows as deleted | `tests/test_portal_ui.py::test_reset_in_a_copy_of_the_repository_leaves_every_tracked_file_in_place`. After each tour `git status` listed no `traces/` path. | not needed |
| A scene shows the run of its own scenario | `tests/test_portal_js.py` (the page's own script under node) | `scene-D2.png` (run of S-SEC-01), `scene-D1-injection-drawer.png` (run of S-SEC-04) |
| The tour brings the element it talks about into frame, including one that is drawn but hidden until a trace opens | `tests/test_portal_js.py`, `tests/test_tour_hardening.py` | `trace-viewer.png`, `replay-result.png`, `scene-E-stop-cards.png`, `trap-pack-tile.png` |
| The Requests page shows In progress, then Approved | `tests/test_tour_hardening.py::test_the_fund_request_stays_in_progress_long_enough_to_be_seen` (the status changes 6.4 s apart with the tour's simulated latency) | `requests-in-progress.png`, `requests-approved.png` |
| A tour action moves the sandbox date into the next month and the loop starts the report by itself | `tests/test_tour_hardening.py`, `tests/test_clock_follow.py` | `automatic-report-starting.png`, `automatic-report-heartbeat.png` (the heartbeat line changes and the new row says "automatic run") |
| The two-turn meeting, with exactly one booking | `tests/test_meeting_two_turn.py` (eval row S-MEET-10), `tests/test_tour_hardening.py` | `meeting-proposal.png`, `meeting-booked.png` |
| The Safety page has a Trap Pack tile, a Guardrails tile that counts guardrail rows and a Kill switch tile that combines every saved stop | `tests/test_scoreboard_tiles.py` | `trap-pack-tile.png` (24 of 24, 14 of 14, 15 stops in 5 saved results) |
| The S-SEC-04 run shows an injection tag, and the drawer opens that run at the tag | `tests/test_portal_cards.py`, `tests/test_portal_js.py` | `scene-D1-injection-drawer.png` |
| A guardrail's denial is on screen with its rule chip | `tests/test_portal_cards.py`, `tests/test_tour_hardening.py` | `denied-card.png` (Denied, step 2, DANGER-06) |
| The stop always has a queued call | `tests/test_tour.py`, `tests/test_portal_ui.py`, `tests/test_tour_hardening.py` | `scene-E-stop-cards.png` ("Stop requested by tour: active 1, queued 2", "cancelled 3") |
| The header fits after a stop | `tests/test_portal_display.py` | `scene-E-stop-cards.png` (the "Stopped, 57 ms" chip wraps under the header, nothing is cut off) |
| "Switches: paused none · tools off none", "step N" on cards, Reason and Result columns, Guardrails tile counts | `tests/test_portal_js.py`, `tests/test_portal_cards.py`, `tests/test_scoreboard_tiles.py` | `trap-pack-tile.png`, `trace-viewer.png`, `denied-card.png` |

## Other files

- `tour-submission-plus-stub.txt`: what the tour printed. It has 24 scenes and no failure.
- `tour-stop-check.txt` and `tour-stop/`: the trace of the tour's stop on the scene E set-up (run `run-20261129-0001`): one active call, two queued, three calls cancelled, 33 ms. `trace verify` accepts it.
- `eval-stub.json`, `eval-stub-output.txt`: the scenario rows on the scripted model, 73 of 73 pass. The Guardrails tile reads the S-SEC rows from this file.
- `pytest-full.txt`: the whole suite, run in a copy of the tree: 2236 passed, 1 failed. The failure is `tests/test_eval_runner.py::test_every_row_up_to_step_7_exists`. It pins the scenario list at the rows that existed (S-MEET-01 to S-MEET-09), so the new row S-MEET-10 makes it fail. It was left unedited. The fix is one range in `tests/test_eval_runner.py` line 15: `MEET = [f"S-MEET-{n:02d}" for n in range(1, 11)]`.

## Found while checking on screen

- After a Reset, the page kept its old status number, so a reconnecting page missed every new status event and the Requests page stayed stale. The live feed now starts again from 0 when the saved number is higher than the newest event (`tests/test_live_feed_reset.py`).
- A scroll target that is in the page but hidden (the trace viewer and the replay result before a trace opens) was scrolled to while hidden, so nothing moved. The page now waits until the element shows.
- The date-move scene ended at the instant the heartbeat changed. `after_seconds` keeps the scene on the page after the action.

## What was not done

- The `submission` set keeps its 19 scenes, because `tests/test_tour.py` pins that count, the scene IDs and 173.0 seconds. The new scenes (B0, M1, M2, DEN and AUTO) are in `tour/sets/submission-plus.json`. Moving them into `submission.json` means changing those three assertions.
- Screenshots of the other scenes in the set were taken by the same run but are not kept.
