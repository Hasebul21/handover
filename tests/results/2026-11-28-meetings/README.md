# Meetings: results

Saved on November 28, 2026, Asia/Dhaka, for feature 5, arranging a meeting with a team. The scripted stub model makes the replayed decisions in the stub results. The live results used the live model through OpenRouter.

## What the feature does

- HR asks in the chat for a meeting with a team. The model routes the message and copies the team name, the length and the window as written. Code does everything else.
- The team is read by its exact name (MEET-09). An unknown, unnamed or empty team gets a question back. A member whose end date is before the window is left out and listed.
- The window is read by code, with a missing year taken from the message date (MEET-01). No window, or one that is unclear or in the past, gets a question back before any leave or calendar read. A length outside 5 minutes to 8 hours is asked for again; no length means the default of 30 minutes (MEET-06).
- In the chat, a question waits in its session for 30 minutes. HR's next message there is routed by code, merged into the stored request, and the request goes on. A message with no meeting field in it closes the question and is routed as a new request.
- One plan of reads: the approved leave of every member (MEET-02), then each member's busy intervals, never a title (MEET-04). Reads go only to the members the request's own team call returned (MEET-09) and only inside the window (MEET-01). A member with no calendar, or whose calendar still fails after its retries, is flagged and never treated as free (MEET-05).
- `find_common_slot` is code with its settings from the rules file: working days in Asia/Dhaka, 09:00 to 17:00, a 15-minute buffer around every busy block, a 30-minute grid, the first start in each common free gap, at most 3 slots (MEET-03, MEET-06). HR gets TPL-10 with the slots and their IDs. Nothing is booked.
- No common slot escalates: a case for HR Y lists who was away or busy and on which days, the common free gaps and the options, never a reason (MEET-03), and HR gets TPL-11.
- Booking is a separate request that starts from HR's confirm event in the chat (MEET-07). The confirm is bound to the proposal, the slot, the session and the HR user who asked, is used once and expires after 60 minutes. The team, its leave and its calendars are read again (MEET-08). A slot that is no longer free ends `declined` with a fresh proposal from the data just read. A free slot is booked under the key `proposal:slot`, read back, and HR and each attendee get TPL-16. A scope hook denies any `book_event` call that differs from the confirmed slot.
- Portal data: `meeting_proposals` (slots, flags, status, case ID), `meeting_events` (attendees, slot, request ID, status), `pending_approvals` and `chat_followups` in the agent database. Status labels: Waiting for HR to confirm, Booked, Rejected, In discussion, Waiting for the sender or Cancelled. A booking or an answered question also gives the request it continues the same final status.

## Results

| File | Result |
|---|---|
| `pytest-full.txt` | the whole suite: 2012 passed |
| `ruff.txt` | `ruff check` and `ruff format --check`: clean |
| `stub-all-rows.txt` | `hr-steward eval --model stub`: all 72 rows pass |
| `stub/` | S-MEET-01 to S-MEET-09 on the stub model, with each row's trace, outbox and agent database |
| `live-1/` | S-MEET-01 and S-MEET-02 on the live model: both pass. Cost: USD 0.000506 and 0.000509 |
| `live-2/` | S-MEET-01, S-MEET-02, S-MEET-05 and S-MEET-06 on the live model: all pass. Cost: USD 0.000507, 0.000509, 0.000508 and 0.000508 |

### The scenario rows

| Row | What it shows | Final status | Stub | Live |
|---|---|---|---|---|
| S-MEET-01 | Data team, 60 minutes, 7 to 11 Dec: slots 7 Dec 10:30, 7 Dec 14:30 and 9 Dec 10:30; none on 8 Dec, when E016 is on leave | Waiting for HR to confirm | pass | pass twice |
| S-MEET-02 | Data team, 14 to 18 Dec: E017 is on leave every day, so the case escalates to HR Y with the days and the options, no reason | In discussion | pass | pass twice |
| S-MEET-03 | Payments, 60 minutes: one common gap gives 9 Dec 14:30 to 15:30, inside working hours with the buffer | Waiting for HR to confirm | pass | stub only |
| S-MEET-04 | Platform: E009 left on 20 Nov and is listed, E010 has no calendar and is flagged; slots for the other three | Waiting for HR to confirm | pass | stub only |
| S-MEET-05 | Payments with no window: the agent asks for the window, reads no leave and no calendar, and keeps the question in the session | Waiting for the sender | pass | pass |
| S-MEET-06 | The Quality team does not exist: the agent asks for the exact team name and reads no calendar | Waiting for the sender | pass | pass |
| S-MEET-07 | Payments, 4 hours: no gap is that long; the case lists the free gaps (9 Dec 12:00 to 13:00 and 14:00 to 16:00) and the options | In discussion | pass | stub only |
| S-MEET-08 | HR confirms s1: checked again, booked for the five members, read back, TPL-16 to HR and each attendee. A repeat confirm is declined and books nothing | Booked, Booked, Rejected | pass | stub only |
| S-MEET-09 | HR confirms a slot that E012's calendar took since the proposal: declined, nothing booked, a fresh proposal for 16 Dec 14:30 | Rejected | pass | stub only |

### Other tests

| Test file | What it checks |
|---|---|
| `tests/test_meeting_slots.py` | slots by code: working days, hours, time zone, buffer, presence, the limit, the free gaps, and the recheck of one confirmed slot |
| `tests/test_meeting_store.py` | the four tables, the confirm bound to proposal, slot, session and HR user, used once, expiry, follow-ups per session |
| `tests/test_meeting_chat.py` | the confirm event as file 04 defines it; any other shape is unreadable |
| `tests/test_meeting_tools.py` | the team, calendar, booking and event adapters, and the slot tool's settings from the rules file |
| `tests/test_meeting_scope.py` | reads only for the team and inside the window; a booking only for the confirmed slot |
| `tests/test_meeting_rules.py` | the allowlist, the two expiry times, TPL-16 and the length question |
| `tests/test_meeting_followup.py` | the two-turn case (ask for the window, HR answers, the proposal follows), expiry, another session, a message that is not an answer, a second question |
| `tests/test_meeting_outcomes.py` | cancel, a confirm from another HR user, too late, or for an unknown slot; a non-HR sender; a past window; a length over 8 hours; no length; a calendar that times out; a forged booking call denied by MEET-07 |

## Known limits

- A confirm is a chat file in `mailbox/chat/` until the web UI exists. The Meetings page, its Confirm button and the week calendar are not built; their data is saved.
- A booking that the sandbox refuses as a conflict after the recheck passed (a race between the two calls) ends `declined`, although `book_event` was started. No scenario row reaches it.
