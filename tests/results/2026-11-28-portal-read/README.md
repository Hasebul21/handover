# HR portal, read side: results

Saved on November 28, 2026, Asia/Dhaka. Every scenario here ran through `hr-steward run --once` as a real process with the scripted stub model, not live decisions. No model key was used.

## What was added

- **A read model, one function set per page** (`src/hr_steward/portal/`). Every navbar page of contract decisions 30 and 31 has a function that the API calls:

  | Page | Function | What it returns |
  |---|---|---|
  | Dashboard | `dashboard.dashboard_page` | request counts by status and by route, open cases, the latest requests |
  | Chatbot | `chat.chat_page` | each chat session with its requests, status and fixed-template replies (HR only) |
  | Requests | `requests.list_requests`, `get_request`, `request_trace` | filters by employee, type and status; the route chip and confidence; one request with its status timeline, its cases and its trace link; the request's trace records |
  | Leave | `leave.leave_page` | balance tiles, a month calendar with approved leave, holidays and weekends, each application with its counted days and status, and the case card with its options when it is In discussion |
  | Attendance | `attendance.attendance_page` | rows for an employee and month with the work mode, and a summary of present, office, remote and absent days and the working days with no row |
  | Remote work | `attendance.remote_work_page` | the remote days per employee for a month |
  | Members | `members.directory`, `members.profile` | the directory (name, team, role, official email, mobile masked to its last 2 digits) with search and a team filter; a profile with masked fields and the change history with Held badges |
  | Fund | `fund.fund_page` | limit, cap and remaining-balance tiles; the fund requests with status chips; the ledger with the balance after each entry and a link to its request's trace |
  | Meetings | `meetings.meetings_page` | proposals with slots and flags, the no-slot case card, booked events and a week calendar |
  | Cases | `cases.cases_page` | case cards with type, who has it, status, options and the linked request |
  | Reports | `reports.reports_list`, `open_report`, `report_download`, `report_progress` | the list by month with status, trigger and counts; the opened report (tiles, a row per employee, the review list, the footer); Markdown and CSV downloads; the running report's progress by batch of 5 and the run a Stop would stop (HR only) |
  | Safety | `safety.safety_page` | the feature and tool switches in force and each run's summary (HR only) |
  | Freshness | `events.events_since` | the status events after an event number |

  The agent table `requests` is never filled, so the request list is built from the `route`, `request_start`, `case_saved` and `request_end` records in the traces, joined with `request_status_events`. Both databases are opened read-only (`mode=ro`).
- **A GET-only API** (`src/hr_steward/web/app.py`) under `/api/portal/`, started by `hr-steward serve` with uvicorn on `127.0.0.1` (default port 8730). `ALLOWED_WRITES` names the five write routes the whole app may ever have: chat, confirm, stop, reset and Try it. Only `POST /api/demo/try/{scenario_id}` is built. It writes a scenario's prepared email or chat message into `mailbox/inbox/` or `mailbox/chat/` as its sender, accepts only the 12 IDs of decision 31, opens each file with exclusive create and refuses (409) if one is already there.
- **Scoping by the server.** The viewer is the employee named by `hr-steward serve --act-as` (default E021, HR X). The HR list comes from the rules file. An HR user sees everyone; an employee sees only their own requests, leave, attendance, fund entries, cases and profile. The directory is open to every viewer, with masked mobile numbers.
- **Masking.** The page functions show masked values. On the way out, every response goes through `portal/mask.py`: keys that name a file path are dropped, a phone-like number keeps its last 2 digits, text that looks like a key is masked, and absolute paths, workspace-relative paths and the workspace folder are hidden.
- **Freshness.** `GET /api/portal/events?after=N&wait=S` returns the status events after event number N (the row number in `request_status_events`, which only grows) and can hold the poll open for up to 25 seconds.
- **Remote work data.** The sandbox `attendance` table has a `work_mode` column, `office` or `remote`. Platform team members (E006 to E010) are remote on each Friday they are present. A remote day is a present day, the row count stays 1014, and the agent's `/v1/attendance` read does not return the column. The seed digest changed to `5ff09d77...` and the three tests that pin it were updated.

## Results

| File | Result |
|---|---|
| `pytest-portal.txt`, `results.json` | the portal tests, the mask tests, the `work_mode` tests and the CLI tests: 66 passed |
| `freshness.txt` | the freshness test three times: each status change seen 7 to 194 ms after the agent wrote it, limit 2 s |
| `pytest-full.txt` | the whole suite: 2088 passed |
| `ruff.txt` | `ruff check` and `ruff format --check`: clean |
| `traces/` | the traces of the runs the masking and freshness tests made |

### The seed check per feature (`tests/test_portal_seed_check.py`)

Each scenario ran in its own workspace through `hr-steward run --once --model stub`.

| Scenario | Page | What the read model returned |
|---|---|---|
| S-FUND-01 | Fund | Approved (green), the ledger entry of USD 50 with balance after USD 50, the remaining tile USD 50, the trace link |
| S-FUND-03 | Fund | Rejected (red) with FUND-01, no ledger entry |
| S-LEAVE-01 | Leave | Approved, the 5 counted days (23, 24, 28, 29 and 30 Dec) on the calendar for E006, 25 Dec as Year-end holiday, the annual balance 0 |
| S-LEAVE-02 | Leave, Cases | In discussion (blue), the `leave_shortfall` case with HR Y and its three options, the balance still 3 |
| S-INFO-03 | Members, Requests | the address change and the Held badge on `mobile_number` from the same request, Partly updated |
| S-REPORT-01 | Reports | Ready, trigger `button`, 25 employee rows, the review list with E018 and E019, the footer, both downloads |
| S-MEET-01 | Meetings | Waiting for HR to confirm, 3 slots for the Data team, no case |
| S-MEET-02 | Meetings | `no_slot`, the `meeting_no_slot` case In discussion with HR Y and its options |

### The API rules (`tests/test_portal_api.py`)

- Every `/api/portal/` route takes GET only, and POST, PUT, PATCH and DELETE on each one return 405.
- The app's write routes are a subset of `ALLOWED_WRITES`, and the Try-it route is one of them.
- Acting as E011, asking for E007's requests, leave, attendance, remote days, fund or profile returns 403, and E007's request and trace return 404. Reports, Safety and Chatbot return 403 to an employee.
- An `X-Act-As` header, an `act_as` query field or cookie does not change the viewer.
- With a planted key, a planted absolute path and planted mobile numbers in the HR database, a case file, an outbox reply and a report CSV, no response from any portal route, as HR or as an employee, carries one of them, the workspace folder or a relative path. The test fails when the outgoing mask is switched off.
- Try it writes exactly one file, equal to the prepared message, refuses IDs outside the set and refuses to overwrite.
- A request with the Host `attacker.example` gets 400, and a write without the `X-Portal-Request` header gets 403 with nothing written; an OPTIONS preflight from another origin gets no CORS header. These two came from a security review after the first commits (DNS rebinding and a cross-site POST to Try it).
- `tests/test_portal_mask.py`: a path under any hidden folder, a workspace folder and an absolute path are hidden, a path key is dropped, an API link stays, a mobile number keeps its last 2 digits and a file stamp stays.
- `hr-steward serve` starts uvicorn on `127.0.0.1` with the chosen port and `--act-as`, and refuses an unknown employee.

## Not built

- The pages themselves, and the chat, confirm, stop and reset routes: planned with the UI step.
- A way to change "Act as" without restarting the server: the brief allows no other write route, so the UI step decides how.
- The optional resolve action for a case In discussion (item 7 of the brief): skipped.

## What went wrong on the way

- The `work_mode` test first expected 1013 attendance rows; the seed has 1014. The test was fixed to the real count before the code changed.
- The outgoing number mask hid the date in an inbox file name such as `20261201T040500Z-1001.json`. `mask_numbers` now keeps the date of a compact stamp.
- The first version of the path mask named the private planning folder, which the pre-push scan flagged. It now hides a path under any hidden folder instead, so it names none.
- A security review of the first commits found that a page on another site could reach the API through DNS rebinding and could POST to Try it. Both are refused now, with tests.
- With S-REPORT-01 and S-MEET-02 in one inbox, one `run --once` handled 3 of 4 requests: BUDGET-14 kept the meeting for the next run after the report used most of the step budget. That is the designed behaviour, so the API test runs `run --once` twice.
