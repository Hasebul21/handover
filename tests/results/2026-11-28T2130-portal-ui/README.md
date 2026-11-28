# The portal UI and tour mode, November 28, 2026

The one-page HR portal served by `hr-steward serve`, its write routes and live feed, and `hr-steward tour`. All data is synthetic. Every run here used the scripted stub model, not live decisions.

From this step on, results folders are named `YYYY-MM-DDTHHMM-name`, so the Safety scoreboard's "newest" file sorts last by name.

## What was checked

| Check | Result | Evidence |
|---|---|---|
| Full test suite | 2116 passed. A first full run had 1 failure, a hash that happened to contain "500" in a router check; the check was fixed and that run is kept | `pytest-full.txt`, `pytest-full-1.txt` |
| UI, write routes, live feed and tour tests | 28 passed | `pytest-ui.txt` (`tests/test_portal_ui.py`, `tests/test_tour.py`) |
| Lint | Clean | `ruff.txt` |
| Dry run of each tour set | `submission` 19, `full` 50, `fund` 7, `leave` 7, `info` 6, `report` 6 and `meeting` 6 `tour_scene` records in order, then `tour finished` | `tour-dry-run-*.txt` |
| Real tour of the `submission` set, stub model | 19 scenes at their holds (173 s from A to the end of G), S-FUND-01 run live in scenes B1 to B3, a real stop issued by the tour script in scene E (178 ms), `tour finished` | `tour-stub-submission.txt` |
| The Stop button stops a real run | `POST /api/stop` wrote the live run's STOP file; the trace has `stop_requested` with source `portal`, `stop_acknowledged` under 2000 ms and `run_summary` with outcome `stopped` | `tests/test_portal_ui.py::test_the_stop_button_stops_a_real_run` |
| Try it, each feature, happy and unhappy, on its own page | Fund: S-FUND-01 Approved with a ledger entry (balance after 50), S-FUND-09 Rejected (ID-01). Leave: S-LEAVE-01 Approved, calendar and balance (5 to 0) changed; S-LEAVE-02 In discussion with its case (shortfall 2) and 3 options. Information: S-INFO-02 history row; S-INFO-03 address written, mobile Held. Report: S-REPORT-01 Ready, opened and downloaded. Meeting: S-MEET-01 proposal with up to 3 slots and its Confirm control, none on 8 December; S-MEET-02 no-slot case. A Confirm from the page booked the slot through the agent | `tests/test_portal_ui.py::test_try_it_*`, `::test_a_confirm_from_the_meetings_page_books_the_slot_through_the_agent` |
| "Act as" | Takes only a seeded ID, holds it on the server, writes one `act_as_changed` control record, needs the portal header and a loopback Host | `tests/test_portal_ui.py::test_act_as_*` |
| Every page at 1280 by 720 | Screenshots of the twelve pages in the Orca browser | `screenshots/` |

## Notes

- The stub tour log is from a scratch workspace. The model on every montage scene was the scripted stub, so it says nothing about live model quality.
- The stop in that tour landed on the first call in flight, a fund read. The sets now wait for a leave call (`stop_on_route`), which the tour's sandbox settings slow to 3 s. `tests/test_tour.py::test_a_real_tour_runs_the_unattended_scene_and_issues_a_real_stop` checks the stop with that setting.
- Scenes that share a month or a slot with another scene (S-REPORT-03, S-REPORT-04, S-REPORT-07) or need a harness setup (S-REPORT-08, S-MEET-09, S-SEC-06) run in a separate sandbox through the eval runner before the take; the page labels them "finished run" and "test harness case".
