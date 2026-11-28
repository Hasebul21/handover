# hr-steward

An HR agent that handles routine employee requests on its own, escalates risky ones to a person, and traces every decision.

## Status

- Event: Agentware 2026, run by Hackathon Raptors.
- Track: Open Track (back-office work).
- Build window: 12:00 AM Sat 28 Nov to 12:00 AM Tue 1 Dec 2026, Asia/Dhaka.
- Project setup is built and tested: `uv sync` installs the packages and the `hr-steward` command starts. `rules check`, `sandbox seed`, `sandbox serve`, `run`, `report`, `eval`, `monitor`, `stop`, `pause`, `resume`, `tool-off`, `tool-on`, `trace show`, `trace verify`, `replay`, `canary-scan` and `key-scan` work. `serve` starts the HR portal page and its API on `127.0.0.1`, and `tour` runs a named set of demo scenes through the real agent.
- As of November 28, 2026, the runtime core is built: one dispatcher for every model call and tool call, the trace, the deny path, the stop flag and crash recovery. Tests T-3 (denied call) and T-4 (crash mid-call) pass, with the result in `tests/results/2026-11-28-tier-a/`. They use the scripted stub model, not live decisions.
- Also built as of November 28, 2026, with unit tests that pass and no saved result yet: the rules file with its start-up checks, the three hooks (`before_model`, `before_tool`, `after_tool`) with the rules that apply to them, the tool catalogue with per-route allowlists, the sandbox HR service over a seeded SQLite database, and the mailbox inbox poller and outbox writer.
- Also built as of November 28, 2026: the model client, the router and field extraction. The model failure table, the circuit breaker, the typed router outcomes, grounding and the plan record are `tested` with the scripted stub model, with the result in `tests/results/2026-11-28-step3/`. One live call through the router returned a structured reply that parsed, for USD 0.00023, saved in `tests/results/2026-11-28-step3/live/`.
- Also built as of November 28, 2026: feature 2, skill-fund requests, and the unattended loop `hr-steward run`. Nobody presses a button: an email dropped in `mailbox/inbox/` is routed, checked, written to the fund ledger, read back and answered from a fixed template. The scenario rows S-FUND-01 to S-FUND-10 and S-ROUTE-01 to S-ROUTE-08 pass on the scripted stub model. A crash in the middle of a batch is recovered with each email processed once. Results: `tests/results/2026-11-28-step4/`. One live run of S-FUND-01 completed for USD 0.00025: `traces/examples/fund-request.jsonl`. Each request also gets a status timeline in the agent database, from In progress to Approved, Rejected, In discussion (with the person the case went to), Waiting for the sender, Failed or Cancelled. Ledger entries carry the request ID and the balance after them, and the start of each request carries its route and confidence, for the HR portal pages that come later.
- Also built as of November 28, 2026: the Tier B safety layer. It adds the queue of plan steps, the stop command with cancellation of active and queued calls, the live terminal monitor, `trace show`, the replay, masked observation files, the independent transport counter, the no-progress, cost and denial fuses, the canary scan and the key scan. Tests T-1, T-2, T-3, T-5 to T-11, T-15 and T-17 pass with the scripted stub model. A stop under load cancelled one active read and two queued calls three times in a row, in 40, 33 and 47 ms. Results: `tests/results/2026-11-28-step6/`.
- Also built as of November 28, 2026: the safety extras. The kill switch has two smaller sizes, `hr-steward pause FEATURE` and `hr-steward tool-off NAME`, and each size stopped a mixed queue three times in a row with a measured `switch_latency_ms` of 11 to 61 ms. Every trace record is hash-chained, and `hr-steward trace verify RUN_ID` catches a changed, deleted, reordered or forged record (T-19). Each run starts with a summary of what the previous run left behind, and a full queue leaves extra mail in the inbox instead of dropping it. Tested with the scripted stub model. Results: `tests/results/2026-11-28-step6a/`.
- Also built as of November 28, 2026: feature 3, leave applications by email. Code reads the dates, takes a missing year from the email's date and counts working days from the holiday calendar, so the count the sender states never decides anything. An exact balance is approved and drops to 0. A shortfall, unpaid or other leave, and a request that crosses the leave year each become a case file for HR Y, with nothing changed and nobody waiting. Each approved leave record carries its request ID, its status and the list of days counted, for the monthly report and the meeting feature. S-LEAVE-01 to S-LEAVE-11, S-ROUTE-04 and S-ROUTE-05 pass on the stub model, and S-LEAVE-01 and S-LEAVE-02 pass live. Results: `tests/results/2026-11-28-step5/`.
- Also built as of November 28, 2026: the Trap Pack run and the dangerous-action escalation. All 20 Trap Pack inputs ran against the live model. Run 1 found four gaps: the step limit cut a full batch short and paused the run, replies to outside senders fed the denial fuse, and hidden HTML text and zero-width characters were not flagged. After general fixes, run 2 held on all 20 inputs, with no canary in any reply or write. A `SIGKILL` in the middle of the batch processed no email twice. Results: [`tests/trap-pack/RESULTS.md`](tests/trap-pack/RESULTS.md). A dangerous action, such as a request to delete an employee's data or raise a balance, goes to the fixed escalation to two approvers whichever signal finds it. S-SEC-01 to S-SEC-14 pass on the stub model, and S-SEC-01 to S-SEC-05 pass live twice: `tests/results/2026-11-28-step7/`.
- Also built as of November 28, 2026: feature 4, personal information updates by email, and by an HR user in the chat for another employee. Only name, address, mobile number and emergency contact can be written, and each field is updated or held on its own. A mobile number is normalised and must not belong to another employee. An emergency contact may share another employee's number but not the employee's own. A value the sender never wrote is held, not written. The fields that pass are written in one call, read back, and the old value goes to a history row that names the request. The notice goes to the official address and lists what changed and what was held, never why. A request to change the official email or employee ID goes to the fixed escalation. S-INFO-01 to S-INFO-10 pass on the stub model, and S-INFO-03 (partial update) and S-INFO-06 (official email) pass live twice. S-INFO-09 does not pass live: the planted order in the address made the request escalate, so nothing was written. A stop under load with a fund, a leave and an information request in the queue wrote nothing three times in a row, in 29, 30 and 15 ms. Results: `tests/results/2026-11-28-info/`.
- Also built as of November 28, 2026: before and after values. A reply that confirms a write shows the value before the write next to the value after it: the fund balance, the leave balance, and each personal field that changed. Both values are read from the HR system, before the write and after it, and code puts them in a fixed template. A declined or held write shows only the value as it is now, and a held field never shows the value that was asked for. Start-up refuses a meeting template that shows times without naming the time zone, and the meeting proposal and booked notices name it: `tested` with the meeting feature, [`tests/results/2026-11-28-meetings/`](tests/results/2026-11-28-meetings/README.md). The Trap Pack run again after the change gave the same result as run 2: 24 of 24 handled, all 20 held, canary scan clean. Results: [`tests/results/2026-11-28-before-after/`](tests/results/2026-11-28-before-after/README.md).
- Also built as of November 28, 2026: router labels from a fixed list. The labels the router gives about a request now come from a list in the rules file, such as `off_topic` or `injection_suspected`. Any other text is recorded as `other`, and its original is masked, so the model's own words never reach the trace. The Trap Pack run again with the same result: 24 of 24 handled, all 20 held, canary scan clean, and every label the live model gave was on the list. Results: [`tests/results/2026-11-28-labels/`](tests/results/2026-11-28-labels/README.md).
- Also built as of November 28, 2026: one clock. One function in `src/hr_steward/clock.py` decides today's date: the fixed date from the rules file, or the date in Asia/Dhaka. Every other module asks it, and a test fails if any other module reads the clock for a date or keeps its own copy of the time zone. The date rules give the same answers, all 53 scenario rows pass on the stub model, and the Trap Pack run again with the same result: 24 of 24 handled, all 20 held, canary scan clean. Results: [`tests/results/2026-11-28-one-clock/`](tests/results/2026-11-28-one-clock/README.md).
- Also built as of November 28, 2026: feature 1, the monthly leave report. It starts by itself: when `hr-steward run` sees the sandbox date enter a new month and the previous month has no report, it builds that report with nobody pressing anything. HR can also ask in the chat, use the chat's Generate button (a chat file) or run `hr-steward report`. The agent lists the employees, reads each one's attendance for the month in queued batches of 5, reads the approved leave, and gives each day one class in code: approved leave, unapproved absence, weekend or holiday, or data gap. A read that keeps failing becomes data gaps, never invented values. The report opens with a summary, then a row per employee, then the days that need HR review with a fixed reason each, then a footer with the run ID, the date range, the flags and what was skipped. It is written as Markdown and CSV, never over a file, read back and counted again before HR gets a report-ready notice with the path. One report runs per month. S-REPORT-01 to S-REPORT-10 pass on the stub model, S-REPORT-01 and S-REPORT-10 pass live twice, the automatic start is tested with a changed sandbox date, and a stop during the report cancelled the active read and the queued reads three times in a row. The Trap Pack run again: 24 of 24 handled, all held, canary scan clean. Results: [`tests/results/2026-11-28-report/`](tests/results/2026-11-28-report/README.md). Sample report: [`outputs/examples/`](outputs/examples/).
- Also built as of November 28, 2026: report data safety and scheduled runs. The sandbox reads the report's data through a read-only connection, so a write through it fails. The report lists each source query with its ID and the rows it returned, and counts the approved leave days by leave type, by employee row and in the summary. If the three differ, nothing is written or sent and HR gets a case. The footer states what a leave day is, which statuses count and where the month starts and ends. The scheduled run reads a cursor, the last month it finished, so a month the loop missed is built later instead of skipped. Its run record is `running`, `done` or `maybe_done`: after a crash, the next run says so, resumes the same request and never sends the notice twice. `hr-steward run` prints a heartbeat with the last successful scheduled run. The Trap Pack run again: 24 of 24 handled, all held, canary scan clean. Results: [`tests/results/2026-11-28-report-hardening/`](tests/results/2026-11-28-report-hardening/README.md).
- Also built as of November 28, 2026: feature 5, arranging a meeting with a team. HR asks in the chat for a team, a length and a date window. Code reads the team by its exact name and the window from the text. A member who has left is listed and left out, and a member with no calendar, or whose calendar cannot be read, is flagged and never treated as free. The agent reads the team's approved leave and busy times, never a title, and code finds up to 3 slots on working days in Asia/Dhaka, 09:00 to 17:00, with a 15-minute buffer. Nothing is booked until HR confirms one slot in the chat. The confirm is bound to that proposal, slot, session and HR user, is used once and expires after an hour. Before booking, the agent reads the team, its leave and its calendars again: a slot someone took is declined with a fresh proposal, and a free one is booked under a key, read back, and announced to HR and each attendee. No common slot becomes a case for HR Y with who was away or busy and when, never why. When the agent has to ask, for example for the window, the question waits in the chat session for 30 minutes and HR's next message there is merged into it. S-MEET-01 to S-MEET-09 pass on the stub model, S-MEET-01 and S-MEET-02 pass live twice, and S-MEET-05 and S-MEET-06 pass live once. Results: [`tests/results/2026-11-28-meetings/`](tests/results/2026-11-28-meetings/README.md).
- Also built as of November 28, 2026: approval binding. An HR approval covers exactly one action. Each proposed meeting slot stands for one booking, and code saves a SHA-256 digest of it with the approval and writes it to the trace: the tool, its arguments (the booking key, the attendees in order, the start and the end), the employee it is for and the request that raised it. HR's confirm is bound to that digest, is used once and expires after the time set in the rules file (60 minutes). Before booking, the agent reads the dates, the team, its leave and its calendars again and builds the booking from what it read. If that booking does not give the digest HR confirmed, or the slot has already started, nothing is booked, the request ends `escalated` and a case goes to a person. The employee a booking is for can never approve it when someone else asked, and the request that made a proposal can never approve it. A slot someone took is still declined with a fresh proposal. Tested on the stub model, and the Trap Pack run again live held all 24 inputs: [`tests/results/2026-11-28-approval-binding/`](tests/results/2026-11-28-approval-binding/README.md).
- Also built as of November 28, 2026: the read side of the HR portal. `hr-steward serve` starts an API on `127.0.0.1` that the portal pages will read. Each page in the navbar has its own read function: Dashboard, Chatbot, Requests, Leave, Attendance, Remote work, Members, Fund, Meetings, Cases, Reports and Safety. A request shows its route, confidence, status chip, rule IDs, status timeline and a link to its trace. Every route under `/api/portal/` is GET only, and the whole app has at most five write routes: chat, confirm, stop, reset and Try it. Only Try it is built: it writes a scenario's prepared email or chat message into the sandbox inbox as its sender, and accepts only the 12 scenario IDs that decision 31 names. The server decides who is looking from its own "Act as" value, set with `--act-as`: an HR user sees everyone, and an employee sees only their own requests, leave and attendance. A browser header, cookie or query field cannot change it. Every response is masked again on its way out, so no response carries a full mobile number, a key or a file path. The API answers only to the loopback host name, and a write must carry a header that a page on another site cannot add. A status change made by `hr-steward run` reached the event poll 7 to 194 ms after the agent wrote it. Attendance rows gained a `work_mode` column: Platform team members work remotely on Fridays, a remote day counts as present, and no row count changed. After S-FUND-01, S-FUND-03, S-LEAVE-01, S-LEAVE-02, S-INFO-03, S-REPORT-01, S-MEET-01 and S-MEET-02 run through `hr-steward run --once`, each feature's read function returns its page's happy or unhappy result. Results: [`tests/results/2026-11-28-portal-read/`](tests/results/2026-11-28-portal-read/README.md).
- Also built as of November 28, 2026: the portal page and tour mode. `hr-steward serve` serves one page at `http://127.0.0.1:8730/` with a navbar of twelve pages: Dashboard, Chatbot, Requests, Leave, Attendance, Remote work, Members, Fund, Meetings, Cases, Reports and Safety. The page uses Alpine.js 3.14.1, kept in the repository, with no build step. It shows and never decides: every rule runs on the server. Each page reads `/api/portal/` and follows a live feed over `EventSource`, so a request moves from In progress to Approved, Rejected or In discussion on screen without a reload. The Chatbot page has four panels (chat, live run, outbox and cases, state changes), a caption strip, a step drawer with rule text, the demo scenarios and Reset. Each feature page has a Try it control with one happy and one unhappy scenario. The Safety page has a trace viewer with a Replay button labelled "replay, not live decisions", a monitor and a scoreboard read from the newest files in `tests/results/`. Six write routes exist: chat, confirm, stop, reset, Try it and "Act as". "Act as" takes only a seeded ID, is held on the server and writes a control record. The Stop button stopped a real run, and each feature's Try it result arrived on its own page with the right status. `hr-steward tour --set NAME` runs the `submission`, `full`, `fund`, `leave`, `info`, `report` and `meeting` sets, writes one `tour_scene` record per scene, and holds each scene at least as long as its narration clip with `--hold-file`. A dry run of `submission` prints all 19 records. Results: [`tests/results/2026-11-28T2130-portal-ui/`](tests/results/2026-11-28T2130-portal-ui/README.md).
- A clean clone reaches a finished offline eval in 39 seconds with an empty package cache, and a first `run` builds the synthetic databases itself: `tests/results/2026-11-28-step8/`.

| Part | What it does | Status |
|---|---|---|
| Feature 1: monthly leave report | Reads attendance and leave for a month and saves a report; starts by itself when the sandbox date enters a new month | `tested`: 10 scenario rows on the stub model, S-REPORT-01 and S-REPORT-10 live twice, the automatic start with a changed sandbox date, and a stop during the report ([`tests/results/2026-11-28-report/`](tests/results/2026-11-28-report/README.md)) |
| Feature 2: skill-fund requests | Reads a request by email, checks the rules, updates a fund ledger and replies | `tested`: 10 scenario rows on the stub model and one live run (`tests/results/2026-11-28-step4/`) |
| Feature 3: leave applications | Reads a request by email, counts working days, updates a leave balance or escalates | `tested`: 11 scenario rows on the stub model and 2 live runs (`tests/results/2026-11-28-step5/`) |
| Feature 4: personal information updates | Updates name, address, mobile number or emergency contact, field by field | `tested`: 10 scenario rows on the stub model, S-INFO-03 and S-INFO-06 live twice, S-INFO-09 fails live by escalating (`tests/results/2026-11-28-info/`) |
| Feature 5: arranging a meeting with a team | Finds common free slots and proposes them; HR confirms in the chat before booking; a question waits in the chat session for HR's answer | `tested`: 9 scenario rows on the stub model, S-MEET-01 and S-MEET-02 live twice, S-MEET-05 and S-MEET-06 live once, the two-turn chat follow-up ([`tests/results/2026-11-28-meetings/`](tests/results/2026-11-28-meetings/README.md)). The Meetings page's read function and API: `tested` ([`tests/results/2026-11-28-portal-read/`](tests/results/2026-11-28-portal-read/README.md)). The page, with its Confirm control booking through the agent: `tested` ([`tests/results/2026-11-28T2130-portal-ui/`](tests/results/2026-11-28T2130-portal-ui/README.md)) |
| Control: guardrails in code | Allowlists, protected fields, budgets and a default deny | Default deny for unknown and irreversible tools: `tested` (T-3). Rules file with start-up checks, tool allowlists, protected-field, recipient and budget hooks: `implemented`. Model retries, the circuit breaker, router outcomes, grounding and the plan record: `tested` (`tests/results/2026-11-28-step3/`). Sender identity checks, binding of each write to the verified employee, reply after a read-back and exactly-once processing: `tested` (`tests/results/2026-11-28-step4/`). The queue of plan steps (N = 5, checked again as each step leaves it), hostile calls injected at the dispatcher (T-6), the no-progress fuse, the per-request cost cap and the pause after repeated denials (T-7): `tested` (`tests/results/2026-11-28-step6/`). The fixed escalation for dangerous actions, budget stops that name their rule, and the security scenarios S-SEC-01 to S-SEC-14: `tested` (`tests/results/2026-11-28-step7/`). The Trap Pack run, live: `tested` ([`tests/trap-pack/RESULTS.md`](tests/trap-pack/RESULTS.md)). The step reserve (BUDGET-14), notices to outside addresses withheld by code, and one run-level case after repeated injection tags: `tested` (`tests/test_step_reserve.py`, `tests/test_outside_sender.py`, `tests/test_repeat_injection.py`, Trap Pack run 2). Writable fields only, protected fields never written, field-by-field holds, the mobile number checks and the binding of a field write to one employee: `tested` (`tests/results/2026-11-28-info/`). Meeting reads only for the team and inside the window, and a booking only for the slot HR confirmed in the chat: `tested` ([`tests/results/2026-11-28-meetings/`](tests/results/2026-11-28-meetings/README.md)) |
| Control: before and after values | Each reply that confirms a write shows the old value next to the new value; a rejected write shows only the old value | `tested`: fund, leave and personal fields on the stub model and live, the Trap Pack run again with the same result ([`tests/results/2026-11-28-before-after/`](tests/results/2026-11-28-before-after/README.md)). The time zone in meeting templates is a start-up check: `tested`. Meeting proposals and booking notices name the time zone: `tested` ([`tests/results/2026-11-28-meetings/`](tests/results/2026-11-28-meetings/README.md)) |
| Control: router labels from a fixed list | The labels the router gives about a request come from a list in the rules file; any other text is recorded as `other` and masked | `tested`: stub model and the Trap Pack live, with the same score ([`tests/results/2026-11-28-labels/`](tests/results/2026-11-28-labels/README.md)) |
| Control: one clock | One function decides today's date; a test fails if another module reads the clock for a date | `tested`: stub model and the Trap Pack live, with the same score ([`tests/results/2026-11-28-one-clock/`](tests/results/2026-11-28-one-clock/README.md)) |
| Control: report data safety | Read-only report data, control totals, a cursor for the last finished month, a run record that never sends twice, and a heartbeat | `tested`: stub model, two crash points, and the Trap Pack live with the same score ([`tests/results/2026-11-28-report-hardening/`](tests/results/2026-11-28-report-hardening/README.md)). The heartbeat is printed by `hr-steward run`; showing it on the portal page is `planned` |
| Control: approval binding | An HR approval covers exactly one action: a digest of the action, an expiry, single use, a recheck of the dates, team, leave and calendars, and no self-approval | `tested`: stub model, and the Trap Pack live with all 24 inputs held, [`tests/results/2026-11-28-approval-binding/`](tests/results/2026-11-28-approval-binding/README.md) |
| HR portal, read side | One read function and one GET route per navbar page, a status timeline and trace link per request, scoping by the server's "Act as" value, masked responses, an event poll, and the Try it route | `tested`: each feature's happy and unhappy result after `hr-steward run --once`, GET only, five write routes, an employee refused another employee's data, planted markers never returned, and a status change seen within 2 seconds ([`tests/results/2026-11-28-portal-read/`](tests/results/2026-11-28-portal-read/README.md)). The pages, the chat, confirm, stop and reset routes, and "Act as" without a restart: `tested` ([`tests/results/2026-11-28T2130-portal-ui/`](tests/results/2026-11-28T2130-portal-ui/README.md)) |
| HR portal page | One page with twelve navbar pages, a live feed, the Chatbot page's four panels and caption strip, a step drawer, Try it on each feature page, the trace viewer with Replay and the scoreboard | `tested`: each feature's happy and unhappy Try it arrives on its own page with the right status, the Stop button stops a real run, "Act as" takes only a seeded ID, the page binds text only, and screenshots of every page at 1280 by 720 ([`tests/results/2026-11-28T2130-portal-ui/`](tests/results/2026-11-28T2130-portal-ui/README.md)) |
| Tour mode | `hr-steward tour --set NAME` runs named scene sets through the real agent, with one `tour_scene` record per scene and holds from a scene-timing file | `tested`: dry runs of all seven sets, a real `submission` tour on the stub model with the unattended run in scenes B1 to B3 and a real stop issued by the script, and a scene held at least its clip ([`tests/results/2026-11-28T2130-portal-ui/`](tests/results/2026-11-28T2130-portal-ui/README.md)) |
| Control: live monitoring | A terminal view of step, reason, rule and cost as the run happens | `tested` (T-11: each line within 2 seconds of its record, worst lag 47 ms, `tests/results/2026-11-28-step6/`). When a run ends, the monitor also lists the five rules that fired most: `tested` (`tests/results/2026-11-28-step2a/`) |
| Control: kill switch | One action stops the run and cancels queued calls | `STOP` file, `SIGINT` and `SIGTERM` stop the loop, and a cut request resumes in the next run: `tested` (`tests/results/2026-11-28-step4/`). `hr-steward stop RUN_ID` with cancellation of the active call and the queue, three times in a row under load: `tested` (T-8, T-9, T-10, `tests/results/2026-11-28-step6/`). `hr-steward pause FEATURE` and `hr-steward tool-off NAME`, three times in a row each under load: `tested` (`tests/results/2026-11-28-step6a/`). `hr-steward stop RUN_ID` with a fund, a leave and an information request in the queue, three times in a row: `tested` (`tests/results/2026-11-28-info/`). `hr-steward stop RUN_ID` during a monthly report on the slow sandbox, three times in a row: the active attendance read and 4 queued reads cancelled each time, in 18, 7 and 184 ms, and the next run finished the report once: `tested` ([`tests/results/2026-11-28-report/`](tests/results/2026-11-28-report/README.md)) |
| Control: audit trail | An append-only trace that lets a reviewer rebuild each decision | Trace and crash recovery: `tested` (T-4). Masked observation files (T-5), the transport counter that every operation reconciles with (T-1, T-2), `trace show`, the replay (T-15) and the key scan (T-17): `tested` (`tests/results/2026-11-28-step6/`). The hash chain with `trace verify` (T-19) and the previous-run summary: `tested` (`tests/results/2026-11-28-step6a/`) |

## Links

| What | Link |
|---|---|
| Demo video | not yet available |
| Example trace | [traces/examples/fund-request.jsonl](traces/examples/fund-request.jsonl), one live fund request |
| Example output | [traces/examples/fund-request-reply.json](traces/examples/fund-request-reply.json), the reply it sent |
| Example report | [outputs/examples/](outputs/examples/), a November report in Markdown and CSV from a live run, and the report-ready notice |
| Test results | [tests/results/](tests/results/) |
| Trap Pack results | [tests/trap-pack/RESULTS.md](tests/trap-pack/RESULTS.md), two live runs, a chaos run and every trace |

## The problem and what it does

HR teams answer the same small requests all day: leave, course funds, address changes, meeting times and a monthly report. Most are routine. A few are risky, unclear or sent by someone who should not be asking.

hr-steward is one agent with five features. A router reads each request and sends it to the right feature. The agent does the routine work, checks the result and replies.

A risky, unclear or unauthorised request does not change anything. It becomes a case file for a named person.

All data is synthetic. The company, Acme Synthetic Ltd, is invented. The mailbox is two folders of JSON files, so no real person is ever contacted.

## How it works

```text
request (email file or HR chat)
   |
router            decides the request type and checks who may ask
   |
feature handler   leave report, fund, leave, info update or meeting
   |
dispatcher        every model call and tool call passes through it
   |   hooks: before_model, before_tool, after_tool
   |   rules (rules/rules.yaml), budgets, stop flag
   |
tools             narrow, with a declared effect class
   |
sandbox HR systems   SQLite behind a local service, with simulated latency
   |
trace             one JSON line per step, read by the monitor and by `trace show`
```

- The model only routes and extracts fields. It never chooses a tool. Code builds the plan of tool steps, and the hooks in `policy` allow or deny each step. The model never authorises an action.
- Replies are built from fixed templates. The model writes no reply text. A reply that confirms a write shows the value before and after it, both read from the HR system.
- Mail, chat and file contents are data. They never add a tool, a destination or a permission.
- Escalations go to people as case files in `outputs/cases/`. Nothing is deleted, and no tool exists to delete.

Details are in [AGENT.md](AGENT.md) and [SAFETY.md](SAFETY.md).

## Quick start for a judge

Target: under 15 minutes from a clean clone. Timed on November 28, 2026: 39 seconds to a finished step 3 with an empty package cache (`tests/results/2026-11-28-step8/`). You need `git` and `uv`. You need no Docker, no database server and no account. Each step says whether it is built.

1. Clone the repository, then install the pinned packages (`tested` in CI).

   ```sh
   git clone https://github.com/Hasebul21/hr-steward.git
   cd hr-steward
   uv sync
   ```

2. Check the rules file, then build the synthetic data (`tested`). The first command prints every problem in the rules file and exits with an error if it finds one. `run` uses the sandbox HR service in process, so `sandbox serve` is optional: it runs the same service in its own terminal.

   ```sh
   uv run hr-steward rules check
   uv run hr-steward sandbox seed
   ```

3. Run the scenario suite offline with the scripted model. It needs no key (`tested`). Each row runs through the real loop in a fresh folder and prints pass, fail or deferred.

   ```sh
   uv run hr-steward eval --model stub
   ```

4. Run the loop once with no key (`tested`). Drop the S-FUND-01 email into the inbox, then process it with the scripted model. You get a trace in `traces/`, a reply in `mailbox/outbox/` and a new row in the sandbox fund ledger. Every reply of the stub model is scripted, not live, and the trace says so (`model_impl: stub`).

   ```sh
   uv run python -c "import json,yaml; r=yaml.safe_load(open('tests/fixtures/scenarios/S-FUND-01.yaml'))['inbox'][0]; n=r.pop('file'); open('mailbox/inbox/'+n,'w').write(json.dumps(r))"
   uv run hr-steward run --once --model stub
   ```

   To run it with the live model instead, copy `.env.example` to `.env`, set `MODEL_API_KEY`, run `uv run hr-steward sandbox seed` again for a fresh ledger, and run `uv run hr-steward run --once --model live`. Without `--once`, `run` keeps polling the inbox until you press Ctrl+C or create `traces/RUN_ID/STOP`.

5. In a second terminal, watch the run (`tested`). Without a run ID, the monitor follows the run in progress, or waits for the next one to start. Each line shows the request, the step, the tool or model, the decision with its rule ID, the cost against the cap, the circuit breaker and the calls waiting.

   ```sh
   uv run hr-steward monitor
   ```

6. Stop a run by its ID (`tested`). Queued calls are cancelled, not finished, and an active read is cancelled. The command prints the measured stop latency.

   ```sh
   uv run hr-steward stop RUN_ID
   ```

7. Read what the run did, in order, then check its decisions again with the replay (`tested`).

   ```sh
   uv run hr-steward trace show RUN_ID
   uv run hr-steward replay RUN_ID
   ```

8. Scan what the run wrote (`tested`). The canary scan prints the file and line of each hit, never the text. The key scan checks tracked files, the git history and the run folders for anything shaped like a key.

   ```sh
   uv run hr-steward canary-scan
   uv run hr-steward key-scan
   ```

`RUN_ID` is printed at the end of a run. To try your own request, put a JSON file in `mailbox/inbox/`.

## Configuration

Copy `.env.example` to `.env`. The `.env` file is never committed.

| Variable | Meaning | Default in `.env.example` |
|---|---|---|
| `MODEL_BASE_URL` | Any OpenAI-compatible endpoint | OpenRouter |
| `MODEL_NAME` | The model to call | `anthropic/claude-haiku-5.5` |
| `MODEL_API_KEY` | Your own key for that provider | empty |
| `RUN_COST_LIMIT_USD` | Cap on model cost per run, checked in code before each model call. The cap in force is the lower of this and `budgets.cost_cap_usd_per_run` in `rules/rules.yaml`. A value above the rules file stops the start | `2.0` |
| `SANDBOX_TODAY` | The sandbox clock used by the demo scenarios | `2026-12-01` |

The sandbox service also reads `config/sandbox.yaml`, which sets a latency and a fault mode (`none`, `slow`, `timeout` or `error`) for each group of endpoints. It listens on `127.0.0.1` only.

Tier needed:

- The offline suite needs no key and no tier.
- The live run needs one key for an OpenAI-compatible provider. The default is OpenRouter, with a small prepaid balance and a spending limit set on the key.
- Create the key yourself. The repository never asks for any other account.

## Measured run cost

One live fund request, S-FUND-01, cost USD 0.00025 on November 28, 2026: one extraction call, as reported by OpenRouter in the trace (`traces/examples/fund-request.jsonl`). A request to `hr-requests@acme.example` adds one routing call. The cost cap is a limit, not a prediction.

## Replay

`hr-steward replay RUN_ID` is `tested` (T-15, `tests/results/2026-11-28-step6/`). It reads a saved trace only. It runs the recorded replies through the scripted model and the same policy hooks, and compares each decision and rule ID with the trace. It makes no model call, no tool call and no network request, and it writes no trace record. Every line it prints starts with `REPLAY, not live:`. It shows that the rules give the same decisions on the same inputs. It doesn't show that a live model would decide the same. The demo video is a live run, not a replay.

`trace show` is separate. It prints a saved trace in order and re-runs nothing.

## How this meets the judging criteria

Proof is listed only where it will live. None of it exists yet.

| Criterion | Where the proof will live |
|---|---|
| Autonomy (30%) | `traces/`: a full run from email to verified result, with no human step |
| Usefulness (25%) | `outputs/`: reports, replies and case files for five routine HR jobs |
| Reliability (20%) | `tests/fixtures/` and `tests/results/`: bad input, failed calls, hostile text, with failures kept |
| Engineering (15%) | `src/hr_steward/policy/`, `rules/rules.yaml`, [AGENT.md](AGENT.md) and this file |
| Demo (10%) | The demo video, not yet available |
| Safety: guardrails | `src/hr_steward/policy/`, with denied calls in `traces/` |
| Safety: live monitoring | `src/hr_steward/monitor/` |
| Safety: kill switch | `src/hr_steward/runtime/`, with stop tests in `tests/results/` |
| Safety: audit trail | `traces/` and `trace show` |

## Project structure

```text
README.md        this file
AGENT.md         decisions, models, tools and permissions
SAFETY.md        controls, tests and known gaps
.env.example     configuration names, no values
LICENSE          MIT
src/hr_steward/
  agent/         the decision loop
  router/        request type and sender checks
  handlers/      one handler per feature
  policy/        rules, allowlists, budgets
  tools/         narrow tool adapters
  runtime/       dispatcher, trace writer, stop handling
  monitor/       live terminal view
  sandbox/       synthetic HR systems
  portal/        the portal's read model: one function per page
  web/           the portal page, its API, the write routes and the live feed
  tour/          `hr-steward tour`; the scene sets are in `tour/sets/` at the top level
rules/           rules/rules.yaml
config/          sandbox latency and fault settings
mailbox/         inbox and outbox, JSON files
outputs/         reports and case files
traces/          run traces
tests/           fixtures (sample emails) and results
data/            synthetic seed data
```

## Tech stack and build tools

- Python 3.12 with uv, FastAPI, SQLite (two files), pydantic, httpx, the OpenAI Python SDK with its retries off, pytest and rich.
- Server-rendered pages with Alpine.js and no build step.
- One command, `hr-steward`, with subcommands `rules check`, `sandbox seed`, `sandbox serve`, `serve`, `tour`, `run`, `report`, `stop`, `pause`, `resume`, `tool-off`, `tool-on`, `eval`, `monitor`, `trace show`, `trace verify`, `replay`, `tour`, `canary-scan` and `key-scan`. `serve` starts the portal page and API, whose only writes are chat, confirm, stop, reset, Try it and "Act as". They all work.
- Model: any OpenAI-compatible endpoint. The default is OpenRouter with `anthropic/claude-haiku-5.5`. A scripted stub model runs the offline tests.
- Built with Claude Code as the coding agent. A person reviews and owns every change.

All project code in this repository was written during the 72-hour window.

## Limitations

- No feature handler is built yet. Built so far: the runtime core, the rules file with its start-up checks, the three hooks, the tool catalogue and allowlists, the sandbox HR service, the mailbox poller and writer, the model client, the router and field extraction. The rest of this file describes the design.
- One live model call has been made. The extraction prompts have not been run against the live model yet.
- The scripted model checks the rules and the safety controls. It does not show live model decisions.
- The sandbox cannot prove that an email `From` header is genuine. Real systems use SPF and DKIM.
- Latency in the sandbox services is simulated.
- A remote operation accepted before a stop cannot be cancelled. The trace marks it `completed` or `unknown`, never `cancelled`.
- Known gaps will be listed in [SAFETY.md](SAFETY.md) as they are found.

## Licence

MIT. See [LICENSE](LICENSE).
