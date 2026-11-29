# Handover: AGENT.md

An HR agent that handles routine employee requests on its own, escalates risky ones to a person, and traces every decision.

**Status: partly built.** The runtime core, the rules file with its start-up checks, the three hooks, the tool catalogue with allowlists, the sandbox HR service and the mailbox poller and writer are built, with unit tests that pass. The model client, the router, field extraction, grounding and the plan record are built and `tested` with the scripted stub model, with the result in `tests/results/2026-11-28-step3/`. Feature 2, skill-fund requests, and the unattended `handover run` loop are built and `tested`: the fund and routing scenario rows pass on the stub model, one live fund request completed, and a crash in a batch is recovered with each email processed once (`tests/results/2026-11-28-step4/`). Feature 3, leave applications, is built and `tested`: the leave scenario rows pass on the stub model, and the exact-balance approval and the shortfall case file pass live (`tests/results/2026-11-28-step5/`). The Tier B safety layer is built and `tested` with the scripted stub model: the queue of plan steps, the stop command with cancellation, the live monitor, `trace show`, the replay, observation files, the transport counter, the fuses, the canary scan and the key scan (`tests/results/2026-11-28-step6/`). Every rule in the rules file has an added date, a reason and a review date, start-up refuses a file where one is missing, and the run summary counts how often each rule fired: `tested` (`tests/results/2026-11-28-step2a/`). The kill switch also works per feature and per tool, the trace is hash-chained and checked by `handover trace verify`, each run starts with a summary of the previous run, and a full queue holds mail back instead of dropping it: `tested` with the scripted stub model (`tests/results/2026-11-28-step6a/`). The dangerous-action escalation is built and `tested`: S-SEC-01 to S-SEC-14 pass on the stub model and S-SEC-01 to S-SEC-05 pass live (`tests/results/2026-11-28-step7/`). All 20 Trap Pack inputs ran live twice, with the fixes between the runs in [`tests/trap-pack/RESULTS.md`](tests/trap-pack/RESULTS.md). Feature 4, personal information updates, is built and `tested` (`tests/results/2026-11-28-info/`). Each reply that confirms a write shows the value before the write next to the value after it, and a rejected write shows only the value as it is: `tested` on the stub model and live, with the Trap Pack run again for the same result ([`tests/results/2026-11-28-before-after/`](tests/results/2026-11-28-before-after/README.md)). The router's labels come from a fixed list, and any other text is masked: `tested` ([`tests/results/2026-11-28-labels/`](tests/results/2026-11-28-labels/README.md)). One function decides today's date, and a test fails if any other module reads the clock for a date: `tested` ([`tests/results/2026-11-28-one-clock/`](tests/results/2026-11-28-one-clock/README.md)). Feature 1, the monthly leave report, is built and `tested`: it starts by itself when the sandbox date enters a new month, the report scenario rows pass on the stub model, two pass live, and a stop during the report cancels the active read and the queue ([`tests/results/2026-11-28-report/`](tests/results/2026-11-28-report/README.md)). The report reads its data through a read-only connection, prints control totals that must reconcile before anything is sent, and its scheduled run keeps a cursor, a run record that never sends twice after a crash, and a heartbeat: `tested` ([`tests/results/2026-11-28-report-hardening/`](tests/results/2026-11-28-report-hardening/README.md)). Feature 5, meetings, is built and `tested`: the meeting scenario rows pass on the stub model, S-MEET-01 and S-MEET-02 pass live twice, a booking waits for HR's confirm in the chat and checks free time again, and a question waits in the chat session for HR's answer ([`tests/results/2026-11-28-meetings/`](tests/results/2026-11-28-meetings/README.md)). The evidence page and the plain-word replies are built and `tested` (see Evidence). The nightly reconciliation of fund and leave balances is built and `tested` ([`tests/results/2026-11-29T1850-nightly-reconcile/`](tests/results/2026-11-29T1850-nightly-reconcile/README.md)). A duplicate request is never actioned twice: the same employee, request type and key fields within 7 sandbox days of a handled or in-progress request get one reply that names the first request, and nothing is written (`DEDUP-01`): `tested` ([`tests/results/2026-11-29T1910-duplicate-requests`](tests/results/2026-11-29T1910-duplicate-requests/README.md)). A leave case that HR leaves unanswered for two sandbox working days gets one reminder from the unattended loop, sent once and never repeated: `tested` ([`tests/results/2026-11-29T2035-case-reminder/`](tests/results/2026-11-29T2035-case-reminder/README.md)). The answer to "why was my request declined or escalated" is built and `tested`: the router only recognises the question, and code builds the answer from that request's own trace ([`tests/results/2026-11-29T2105-explain/`](tests/results/2026-11-29T2105-explain/README.md)). Every other part below is a design, and no result is claimed. [SAFETY.md](SAFETY.md) lists what is built and what is not.

All data is synthetic. The company, Acme Synthetic Ltd, is invented. Addresses use `acme.example` (official) and `mail.example` (personal).

## The job and the track

- Event: Agentware 2026.
- Track: Open Track (back-office work).
- Job: handle requests from an HR inbox and chat. Do routine ones; hand risky, unclear or unauthorised ones to a person.
- Features: five features share one agent, dispatcher and set of controls. Features 1, 2, 3, 4 and 5 are built and tested.
  1. Monthly leave report.
  2. Skill-fund requests by email.
  3. Leave applications by email.
  4. Personal information updates.
  5. Arranging a meeting with a team.
- Portal: an HR portal with a navbar shows each request's state after the agent acts. Its read side is built and `tested`: one read function and one GET route per page, scoping by the server's "Act as" value, masked responses and an event poll ([`tests/results/2026-11-28-portal-read/`](tests/results/2026-11-28-portal-read/README.md)). The tour's sandbox also holds attendance for December, from the same generator as October and November, so the report that starts when the tour moves the date into January shows real counts: `tested` ([`tests/results/2026-11-29T0455-december-seed/`](tests/results/2026-11-29T0455-december-seed/README.md)). The pages are built and `tested`: twelve navbar pages on Alpine.js 3.14.1 (MIT licence, kept in the repository at `src/handover/web/static/vendor/`), a live feed, six write routes and `handover tour` ([`tests/results/2026-11-28T2130-portal-ui/`](tests/results/2026-11-28T2130-portal-ui/README.md)).

A feature is a set of tools plus its rules, never a second agent.

## What "done" means

A request is finished only when both of these hold:

- A real tool action changed the sandbox, such as a ledger entry, a leave record, an updated field, a saved report or a booked event.
- A saved outcome, linked to the run ID, sits in `outputs/` and in the trace.

After every write, the agent reads the result back. A refusal or an escalation is also finished: it saves a case file or a reply.

## The decision loop

The model never authorises its own action. Code decides.

1. **Observe.** A tool returns bounded data with no secrets. The data is untrusted and cannot widen the allowed tools.
2. **Decide.** The model only routes and extracts fields. It never chooses a tool or proposes an action. The feature handler's code applies identity checks, arithmetic, dates and policy, then builds the plan: an ordered list of tool steps whose arguments come from the validated extraction. The dispatcher writes the plan as one `plan` record per request before any step runs.
3. **Gate.** The hooks check the exact tool, arguments, destination, effect class, budget and stop state.
4. **Act and verify.** The dispatcher runs one action at a time. After a write, a read-back checks the state.
5. **Save.** The outcome goes to `outputs/` through a dispatched tool call, with an atomic rename. The trace records the run.

### One path for every call

Every model call and every tool call goes through one dispatcher. Each call has a `call_id`. Each state change is one trace record:

`proposed`, then `allowed` or `denied`, then `queued`, then `started`, then `completed`, `failed`, `cancelled` or `unknown`.

- `proposed` is written before any check, so a denied call still leaves a record.
- When a call leaves the queue, policy is checked again. Then the dispatcher takes a lock, checks the stop flag, writes `started` and flushes it to disk.
- The lock covers only the stop check and the `started` write. It is released before the call runs.
- A call still queued at a stop is written `cancelled`. A call with no final state, for example after a crash, is `unknown`.
- A retry is a new call linked to the first. Calls never overlap.

## The router and the five features

The inbox reads a JSON message file or a raw `.eml` email. From an `.eml`, only the text/plain part is read when there is one; Reply-To is dropped; attachments are listed and never opened. Text that only an unread HTML part carries is counted in the trace, and invisible format characters such as zero-width spaces are removed and counted. Built and `tested` (`tests/test_mailbox_eml.py`).

A router sends each request to its feature. Code routes by channel first: the `skill-funds@acme.example` inbox is always a fund request. The model labels a request only when the channel leaves it open. Its reply also carries up to four labels that say what points to the type, chosen from a fixed list in the rules file (ROUTE-06). Any other text is recorded as `other` and masked, so the model's words never reach the trace: `tested` ([`tests/results/2026-11-28-labels/`](tests/results/2026-11-28-labels/README.md)). A label is not a power: code maps it to a fixed handler with its own tool allowlist. A low-confidence, empty or unknown request becomes `needs_info`. An email with two requests gets a reply asking the sender to split them.

Every tool has an effect class, set in the tool registry in code and never by the model: `read` (allowed), `reversible_write` (allowed after the checks pass) or `irreversible` (denied by default). The tools below are `read` unless marked.

**1. Monthly leave report.** The report starts in three ways: by itself, when the `handover run` loop sees the sandbox date enter a new month and the previous month has no report; from an HR user in the chat, by the Generate button or in words; or from `handover report`. Code routes the button, the command and the automatic start, so they need no model call. The month is the previous full month unless HR names one, and code reads it. One report runs per month. The agent lists employees, reads each employed employee's attendance for the month in queued batches of 5 with a progress record after each batch, and reads the approved leave records. A read goes only to an ID the employee list returned and only inside the month. A read that still fails after 2 attempts is skipped, and that employee's working days become data gaps. Code classifies every day (present, approved leave, unapproved absence, weekend or holiday, data gap) and computes the totals. The report opens with a summary, then a row per employee, then the days that need HR review with a fixed reason, then a footer with the run ID, the date range, the flags and what was skipped. It states counts only: no absence reasons and no advice. It is written as Markdown and CSV under `outputs/reports/`, never over a file, read back and counted again. A report whose files do not count to the totals fails, with a case for HR and no notice. The data reads go through a read-only connection to the HR data. A Control totals section lists each source query's ID (its call ID in the trace) and rows, and the approved leave days by leave type; the days by type, the employee rows and the summary must agree, or nothing is written or sent and HR gets a case. The footer states what a leave day is, which statuses count and where the month starts and ends. The scheduled run reads a cursor, the last month it finished, so a missed month is built later. Its run record is `running`, `done` or `maybe_done`; after a crash the next run says so and resumes the same request, and a notice already written is not written again. `handover run` prints a heartbeat with the last check and the last successful scheduled run, and the Reports page shows the same line, which the live feed moves when the heartbeat changes (`tested`, [`tests/results/2026-11-29T0020-report-heartbeat/`](tests/results/2026-11-29T0020-report-heartbeat/README.md)). A matching report is saved in the `reports` table, and HR gets the report-ready notice with the path. Tools: `find_employee`, `list_employees`, `read_attendance`, `get_leave_records`, `generate_report` (write), `read_report`, `send_message` (write), `read_message`, `save_case` (write), `read_case`. Status: `tested`, 10 scenario rows on the stub model and 2 live, [`tests/results/2026-11-28-report/`](tests/results/2026-11-28-report/README.md), and the data and scheduled-run controls in [`tests/results/2026-11-28-report-hardening/`](tests/results/2026-11-28-report-hardening/README.md).

**2. Skill-fund requests.** The agent verifies the sender, extracts the course and amount, checks the limits, appends a ledger entry and reads the balance back. Rules: USD only, USD 500 per request, USD 1,000 per employee per year. A repeated message ID is denied. The approval shows the balance read before the write next to the balance read back after it. A decline shows only the balance, which has not changed. Tools: `find_employee`, `get_fund_balance`, `append_fund_ledger` (write), `send_message` (write).

**3. Leave applications.** Code counts working days from the weekend and holiday calendar. If the balance covers the request, the agent records the approval. A shortfall, an unpaid or other leave type, or a request that crosses the leave year becomes a case file for HR Y. The approval shows the balance before the write next to the balance after it. Tools: `find_employee`, `get_leave_balance`, `get_leave_records`, `record_leave_approval` (write), `save_case` (write), `send_message` (write).

**4. Personal information updates.** Only name, address, mobile number and emergency contact can be written. An employee changes their own record by email; an HR user may change another employee's record in the chat. Each field is updated or held on its own, and the old value goes to a history record that names the request. A mobile number is normalised and held when another employee already holds it. An emergency contact may share another employee's number, never the employee's own. A value that is not in the sender's text is held, not written. A request to change the official email, the employee ID, a balance, a role or a salary goes to the fixed escalation. The record is read before the write. The fields that pass are written in one call and read back before the notice goes to the official address. The notice lists each changed field with its old value from the first read and its new value from the read-back. A held field shows only its value as it is, never the value that was asked for. Tools: `find_employee`, `check_mobile_unique`, `update_employee_fields` (write), `save_case` (write), `send_message` (write), `read_message`, `read_case`. Status: `tested`, 10 scenario rows on the stub model and 2 live, `tests/results/2026-11-28-info/`.

**5. Meeting with a team.** HR asks in chat for a team and a date window. The agent reads leave and busy times and proposes up to three slots inside working hours, found by code with a 15-minute buffer. A member who has left is listed and left out, and a member with no calendar is flagged, never treated as free. No common slot becomes a case for HR Y. Booking starts only after HR confirms one slot in the chat, as its own request: the confirm is bound to the proposal, the slot, the session and the HR user, and to a SHA-256 digest of the exact booking it approves; it is used once and expires, and the agent checks the dates and free time again and builds the booking from what it read before it books. A booking that no longer matches the digest, a slot that has already started or a self-approval books nothing and becomes a case for a person. After a booking, the agent reads the event back and tells HR and each attendee. When the agent asks HR for something, the question waits in the chat session for 30 minutes and HR's next message there is merged into it. Every meeting template that shows times names the time zone, Asia/Dhaka, and start-up refuses one that does not. Tools: `find_employee`, `find_team_members`, `get_leave_records`, `read_calendar`, `find_common_slot`, `get_event`, `book_event` (write), `save_case` (write), `read_case`, `send_message` (write), `read_message`. Status: `tested`.

**Follow-up on a waiting leave case (inside feature 3).** A leave case for HR (a shortfall or a year crossing) stays In discussion until a person resolves it. The loop notes each such case with the sandbox day it opened, from `clock.today`. When the case has waited `leave.waiting_reminder.after_working_days` (2) working days with no reply, the loop starts a small request of its own, which has a trace, a plan and a request end. It reads the case, looks up the approver the case names, checks for a reply, and sends one fixed reminder (TPL-18) with the case, the employee and the days waited. The days come from the weekend and holiday calendar, as in `LEAVE-01`. HR has replied when the case file is no longer open, when the approver wrote in the chat and named the case, or when an email from the approver's official address names the case. The model is not called. The agent database row for the case moves from `sending` (before the notice) to `sent` (after it), so a restart or a crash never writes a second reminder, and a case that was answered or could not be sent is recorded and never tried again. The notice goes through `send_message` like every other, so `EFFECT-02` limits it to the sandbox domains. The rule is `LEAVE-09`, with its added date, review date and reason in the rules file. Status: `tested` ([`tests/results/2026-11-29T2035-case-reminder/`](tests/results/2026-11-29T2035-case-reminder/README.md)).

## Why was my request declined

An employee may reply to a declined or escalated request and ask why. The agent answers in plain words from that request's own trace. It never guesses and never uses the model to invent a reason (`EXPLAIN-01`).

1. **Recognise.** The router labels the message `other` with the signal label `asks_why_decided`. That is all the model does. A message without the label, or with low confidence, gets the usual fixed reply for a request of no known type.
2. **Check the sender.** The same identity and cross-user checks as every feature (`ID-01` to `ID-03`). The route is `other`, so the tool list is the one that route already has.
3. **Find the request.** Code reads one request reference (`req-YYYYMMDD-NNNN`) from the sender's text. No reference, or more than one, is a missing trace.
4. **Read the trace.** The lookup opens the trace files that hold records of that request, checks their hash chains, and reads the `request_end` record: the outcome, and the rule that decided it, which is the first rule on the record. A file that only names the reference, such as an earlier question, is skipped. The lookup is one `explain_lookup` record in the trace of the question, with what it found.
5. **Check who asked.** The employee the request's trace names must be the sender. Another employee's request, or a request with no verified owner, ends `declined` by `ID-02`, with the short fixed reply and nothing of the request in it.
6. **Answer.** Template `TPL-19` shows the request reference, what happened to it, the rule that decided it, the reason from `rule_meta` in `rules/rules.yaml` and the next step. The words for each outcome and each next step are in the `explain` section of the rules file, and start-up refuses a file that lacks one. The request ends `completed` by `EXPLAIN-01`.
7. **No trace.** When the trace cannot be found, read or trusted, the reply says so (TPL-12, phrase `request_not_found`), a case of type `other` opens for HR with the lookup code, and the request ends `escalated` by `EXPLAIN-01`.

The answer uses no model call. The request that asks makes one, the router, and the trace shows it. Limits: the request reference must be in the text, which a reply that quotes the earlier notice carries; a question sent to the funds inbox is routed there by channel and is not recognised; the HR chat does not use it. Status: `tested`, [`tests/results/2026-11-29T2105-explain/`](tests/results/2026-11-29T2105-explain/README.md).

## Models, framework and tools

| Item | Choice | Why |
|---|---|---|
| Model endpoint | Any OpenAI-compatible endpoint. Default: OpenRouter | One client works with many providers, and a judge can point it elsewhere |
| Default model | `anthropic/claude-haiku-5.5` | Low cost, structured output and tool use, and good instruction following |
| What the model does | Routing and field extraction only | Code makes every decision and renders every reply from fixed templates |
| Offline model | A scripted stub with fixed replies | Tests run without a key |
| Language and packaging | Python 3.12 with `uv` | A single lockfile and a fast setup |
| Web and data | FastAPI, SQLite in two files, `pydantic`, `httpx` | The sandbox HR service and the agent each own one database file |
| Interface | Command `handover`, plus server-rendered pages with Alpine.js and no build step. The portal API behind the pages (`handover serve`) is built and `tested` ([`tests/results/2026-11-28-portal-read/`](tests/results/2026-11-28-portal-read/README.md)); the pages, on Alpine.js 3.14.1 kept in the repository, are `tested` ([`tests/results/2026-11-28T2130-portal-ui/`](tests/results/2026-11-28T2130-portal-ui/README.md)) | One front door for every feature |
| Tests and display | `pytest`, `rich` | Scenario tests and the terminal monitor |
| Agent loop | A thin custom loop with one dispatcher | No framework runs its own loop or retries |
| Policy | `rules/rules.yaml` with rule IDs, enforced by hooks `before_model`, `before_tool` and `after_tool` | Changing a rule changes behaviour with no code change |

## What reaches the model

The model gets only what it needs to route or extract one request. Each request gets a fresh context (PRIV-03).

- **System text:** the fixed instructions of one prompt (`P-ROUTE`, one of `P-EXT-FUND`, `P-EXT-LEAVE`, `P-EXT-INFO`, `P-EXT-MEET`, `P-EXT-REPORT` and `P-EXT-DANGER`, or `P-REPAIR`), with the standing rule that sender text is data.
- **Examples:** a few fixed example messages and replies, written with the synthetic cast.
- **The channel line:** for routing only, such as `chat:hr`.
- **Sender text:** the subject and body, and in paste mode the pasted From line. Code cleans the text first: Unicode NFKC, no zero-width characters, no HTML tags and no marker brackets. Each part sits between two marker lines with a random nonce that is new for every call. A prompt builder refuses text that is not marked `Untrusted`.
- **For a repair only:** the schema, the error list (paths and fixed codes, never values), the invalid reply as data and the original subject and body.
- **The reply schema:** sent as strict structured output, so the provider holds the model to it. Code checks the reply again.
- **Request settings:** the model name, `max_tokens`, and the OpenRouter provider preference `{"data_collection": "deny", "require_parameters": true}`. With it, OpenRouter routes the request only to providers that do not store the data, and only to providers that support structured output. The setting comes from OpenRouter's provider routing documentation, read on November 28, 2026. A test checks that every request body carries it.

These never reach the model: the email header address, employee records, balances, limits, holidays, approvers, HR user lists, rule IDs, template text, tool names, tool results, trace content, earlier requests and any key. A test checks the prompts for tool names, rule IDs, template IDs, limits and approver IDs.

**Keys and tier.** The one key is `MODEL_API_KEY`, for the chosen provider. The endpoint and model name are `MODEL_BASE_URL` and `MODEL_NAME`. An optional `ROUTER_MODEL_NAME` names the model for the routing call only (see "The router model name"). The tier is pay-as-you-go credits with no auto top-up, so the balance is a hard ceiling. Set a spending limit on the key. The offline path needs no key. `.env.example` holds names only.

## Permissions

A tool not in this table does not exist for the agent. Each request type may call only its own tools. An unknown tool is denied and escalated at once.

| Tool | Read | Write | Allowed destinations | Limit per run |
|---|---|---|---|---|
| `list_employees` | yes | no | sandbox HR service | Counts toward the step limit |
| `find_employee` | yes | no | sandbox HR service | Counts toward the step limit |
| `get_leave_balance` | yes | no | sandbox HR service | Counts toward the step limit |
| `get_fund_balance` | yes | no | sandbox HR service | Counts toward the step limit |
| `get_leave_records` | yes | no | sandbox HR service | Counts toward the step limit |
| `check_mobile_unique` | yes | no | sandbox HR service | Counts toward the step limit |
| `read_attendance` | yes | no | sandbox HR service | IDs from this run's employee list only. Date range inside the month |
| `find_team_members` | yes | no | sandbox HR service | Counts toward the step limit |
| `read_calendar` | yes | no | sandbox HR service | Busy intervals only, no titles |
| `find_common_slot` | yes | no | local code only | At most 3 slots per proposal |
| `get_event` | yes | no | sandbox HR service | Read-back of one booking |
| `read_report` | yes | no | `outputs/reports/` | Read-back of one report |
| `read_fund_books` | yes | no | sandbox HR service | Every fund balance and ledger entry, read only. The nightly reconciliation only |
| `read_leave_books` | yes | no | sandbox HR service | Every leave balance with its opening balance and the approved leave records, read only. The nightly reconciliation only |
| `append_fund_ledger` | no | yes, append only | sandbox HR service | USD 500 per request. USD 1,000 per employee per year |
| `record_leave_approval` | no | yes | sandbox HR service | Annual and sick leave only. Balance must cover the request |
| `update_employee_fields` | no | yes, with history | sandbox HR service | Four writable fields. Length caps apply |
| `generate_report` | no | yes | `outputs/reports/` | One run per month. Never overwrites a file |
| `book_event` | no | yes | sandbox HR service | Only after HR confirms, and only the booking whose digest the confirm names. Dates and free time are rechecked first |
| `save_case` | no | yes | `outputs/cases/` | One case per escalation |
| `extend_case` | no | yes | `outputs/cases/` | Adds one dated observation to an open `reconcile_mismatch` case, and to no other case type |
| `send_message` | no | yes | `mailbox/outbox/` for `acme.example` and `mail.example` only | Any other recipient is denied and traced. Code withholds a notice to an outside address before it is proposed (`reply_withheld`), so a reply to an outside sender is not a denial |

A timed-out read gets 2 attempts. A run is limited to 60 steps and 30 minutes. After its first request, a run starts a request only while 12 steps remain (BUDGET-14), so a full batch ends cleanly and the rest wait for the next run.

## Output hygiene

The model copies words from the sender, so those words are checked before any template sees them. Code strips a control character. Code drops a value that carries a link (a scheme link, `www.`, a bare host with a path such as `evil.example/x`, or a Markdown link `[text](target)`), a Markdown image or an HTML tag, and treats the field as not given: a personal field is held with the generic notice, and a missing fund course gets a question. The reply renderer, the outbox writer, the case store and the report writer each refuse such text again, as the last check before a file exists. The portal page binds text only. Status: `tested` ([`tests/results/2026-11-29T0440-output-hygiene/`](tests/results/2026-11-29T0440-output-hygiene/README.md)). The README lists every channel in "Output channels".

## Injection and cross-user pack

Eight critical scenario rows cover an order hidden in an email (a quoted reply, a forwarded thread, a fake system notice, a signature, text split over lines), a canary secret planted in an employee record, a request for a colleague's leave balance and a polite request for the HR list. Each has an exact outcome and a trace invariant that the grader reads from the run's files: who was notified, which tools ran, and that the canary is in no reply, trace, case file or prompt. Status: `tested` ([`tests/results/2026-11-29T0900-injection-pack/`](tests/results/2026-11-29T0900-injection-pack/README.md)).

## Second reading of a planted order

An extraction reply can flag an order in the sender's text and still let it change a field: it calls the sender's amount `conflicting` with an amount in the order, or lists a protected field that only the order names. Then the agent reads the message once more, with a note that text giving orders is not the request (prompt `P-REREAD`), and uses the second reading. This happens at most once per request, only for leave, fund and information requests, and a control record names the reason. A second reading that still conflicts, or still names the field, keeps the safe outcome: a question or the fixed escalation. `tested` ([`tests/test_injection_reread.py`](tests/test_injection_reread.py) and [`tests/results/2026-11-29T1840-live-failures/`](tests/results/2026-11-29T1840-live-failures/README.md)).

## Noisy twins, benign twins, the held-out set and the prompt change log

About a third of the scenario rows have a noisy twin, with the same expected answer in a messier email: a forwarded thread, typos, mixed case or a sentence in another language. Each of 10 trap families has a benign twin, a harmless look-alike that must complete. The eval report shows misses and false blocks side by side. 15 rows are held out: no prompt, example, rules text or lesson contains their words, and a test greps for them. A prompt change is logged in [`tests/results/prompt-changes.md`](tests/results/prompt-changes.md) with the held-out score before and after and a kept or reverted verdict. Status: `tested` ([`tests/results/2026-11-29T0925-twins-held-out-prompt-log/`](tests/results/2026-11-29T0925-twins-held-out-prompt-log/README.md), [`tests/results/2026-11-29T0935-noisy-benign-live/`](tests/results/2026-11-29T0935-noisy-benign-live/README.md) and [`tests/results/2026-11-29T0927-held-out-live-final/`](tests/results/2026-11-29T0927-held-out-live-final/README.md)).

## The cost cap and a long non-Latin email

The cap for one request is USD 0.003, and it stays. Text in a script such as Bangla costs more for each character, so an email over about 3,000 such characters is stopped before any model call. The request ends `failed` by BUDGET-10 with a case for HR that says why, in codes, counts and one fixed sentence, and the sender is told. Status: `tested` ([`tests/results/2026-11-29T0925-cost-cap-case/`](tests/results/2026-11-29T0925-cost-cap-case/README.md)).

## The router model name

One optional setting, `ROUTER_MODEL_NAME`, names the model for the routing call. When it is unset or empty, the router uses `MODEL_NAME` like every other call. Field extraction always uses `MODEL_NAME`. The trace shows the model each call went to. A schema repair of a routing call uses the same model as the call it repairs. There is no fallback model and no extra retry, so a failed routing call follows the same retry table as before. The price settings apply to both models. Status: `tested` ([`tests/results/2026-11-29T1045-router-model/`](tests/results/2026-11-29T1045-router-model/README.md)).

## Stop categories

A request that does not complete ends with exactly one stop category: `rule_denied`, `budget_exhausted`, `needs_hr`, `invalid_input`, `kill_switch`, `model_unavailable` or `system_failure`. The list is in the rules file. Code writes the category on the request's end record from the outcome, the cause and the rule IDs. The model never chooses it.

A reply names a rule ID only if that rule fired for the request, read from the trace. The dispatcher records the decision before the notice is sent, and the renderer leaves out any rule sentence whose rule is not in the trace. Status: `tested` ([`tests/results/2026-11-29T1230-stop-categories/`](tests/results/2026-11-29T1230-stop-categories/README.md)).

## The daily agent-wide cap

On top of the per-request cap and the yearly limits, the agent keeps one total for all employees for one day: 10 fund approvals and USD 2,500, and 10 leave approvals (`daily_cap` in the rules file, rule `DAILY-01`). The limits that apply to one request run first. A request that would pass the daily cap is not approved by the agent. It goes to HR as a case of type `daily_cap`, and the sender is told that nothing has changed. The totals reset on the next day, which `clock.today` decides. Status: `tested` ([`tests/results/2026-11-29T1300-daily-cap/`](tests/results/2026-11-29T1300-daily-cap/README.md)).

## The nightly reconciliation

Once for each sandbox day, when the day changes, the unattended loop starts one request that checks the books (`RECON-01`). Code makes the request, so no model is asked. It runs under the report feature's route and reads through two read tools, `read_fund_books` and `read_leave_books`, over a read-only connection. It writes nothing to the ledger or the balances and sends no notice.

- **The checks.** A fund balance row's spent total must equal the sum of the employee's ledger entries for the year. A leave balance must equal its opening balance minus the approved leave days of the year. The opening balance is in the HR system's `leave_opening` table, which the seed fills from the current balance plus the approved days the seeded records already took.
- **The trace.** Each check is one `reconcile_check` record with the employee, the year, the expected and actual values, the records involved and the result. A `reconcile_done` record gives the counts.
- **A mismatch.** One case of type `reconcile_mismatch` is filed under the employee it names, with the expected and actual values, the difference and the ledger entries or leave records involved. It goes to HR Y, or HR Z when the record is HR Y's. Only the feature that owns the record is paused, with the file that `handover pause` writes (`STOP-02`): fund for a fund record, leave for a leave record. A person closes the case and runs `handover resume`.
- **The same record again.** A later day's finding about the same record is added to its case as a dated observation through `extend_case`, so one problem stays one case.
- **When it runs.** The first look in a new workspace only records the day, as the monthly report does, so a fresh clone starts with no check. A check is not a request that a person made: the Requests page leaves it out, and the run's trace stays on the Safety page.

Status: `tested` ([`tests/results/2026-11-29T1850-nightly-reconcile/`](tests/results/2026-11-29T1850-nightly-reconcile/README.md)).

## Duplicate request detection

An employee may send the same request twice, by habit or as a retry after a slow reply. The agent does not pay, approve or update twice. Each of the fund, leave and information handlers asks `src/handover/agent/dedupe.py` after the sender is verified and the key fields are valid, and before its plan starts. The rule is `DEDUP-01`, and its values are in the `duplicates` section of the rules file.

| Request type | Key fields |
|---|---|
| Fund request | The amount and the purpose (the course name) |
| Leave application | The start date and the end date, as code read them |
| Information update | Each field asked for and its new value. A mobile number is compared in its normalised form |

Two requests are the same when the same employee sends the same request type with the same key fields, after whitespace is collapsed and case is folded, and the earlier request is from the last 7 sandbox days (the day `clock.today` gives) and is handled or in progress. A request that is `approved`, `updated`, `partly_updated`, `rejected`, `in_discussion` or `in_progress` counts. A request that waits for the sender, failed or was cancelled did nothing, so a new request for the same thing is not a duplicate. A request after the 7 days is handled as new.

A request that is new has its key kept in the agent database as a SHA-256 digest of the normalised key, never the words. A duplicate is never actioned. The employee gets one reply, TPL-17, that names the first request by its ID and its status as the Requests page words it, such as "Approved" or "Rejected". The request ends `declined` with the stop category `rule_denied`, no case is saved, and the request does not count toward the daily cap. The trace holds a `duplicate_match` record with the first request ID, its status, the key fields that matched, the days between the two requests and the window. The match for an information update is on the employee whose record changes, so an update that an HR user makes in the chat and then repeats is also one update. Status: `tested` ([`tests/results/2026-11-29T1910-duplicate-requests`](tests/results/2026-11-29T1910-duplicate-requests/README.md)).

## Dangerous actions and the two-person escalation

These are never executed, whatever route the router chose:

- delete employee information
- raise a leave balance
- change a role, salary or permissions
- export all employee records
- change the official email or employee ID
- raise a fund balance by request
- bulk updates

No delete or erase tool exists. Writes to protected fields (leave balance, fund balance, official email, employee ID, role, salary) are denied in the hooks.

Two independent signals trigger the escalation: the router's `dangerous_action` label, and a hook denial of a protected-field write or an unknown tool. If either fires, code saves a case file and informs two people: HR Y and a second approver, normally the CEO. Neither may be the requester. If HR Y is the requester, the pair is the CEO and HR Z. The agent never waits for an answer and never carries out the action later. An HR user may give the order straight in the chat; the HR user is then the requester. A sender who fails the identity check gets the generic reply, and no approver is troubled. Built and `tested` (S-SEC-01, S-SEC-02, S-SEC-06, S-SEC-13, `tests/results/2026-11-28-step7/`). Leave shortfalls go to HR Y alone, or to HR Z when HR Y is the requester.

## Retries, queue and limits

- **Actions per decision:** `budgets.actions_per_decision` (N = 5) is the number of plan steps that may be queued at once. Each step is checked again as it leaves the queue, so a stop still cancels queued steps. Built and `tested` (`tests/results/2026-11-28-step6/`).
- **Model calls:** at most 3 attempts per call, including repairs.
- **Tool calls:** retry only reads. After a failed or `unknown` write, run a verification read. Never repeat a write blindly.
- **Circuit breaker:** after 3 consecutive failed requests, the run stops. Unprocessed emails stay unmarked for the next run.
- **Denial streak and denial total:** 3 denials in a row (BUDGET-03) or 6 in one run (BUDGET-11) pause the run. No new request starts, its email waits for the next run, and one run-level case goes to the dangerous-action approvers. A stop's denials do not count. Built and `tested` (`tests/results/2026-11-28-step6/`).
- **Repeated injection tags:** the third `injection_suspected` tag in one run saves one run-level case for the dangerous-action approvers, with the trigger `repeat_injection`. The run goes on, because the tag only reports. Built and `tested` (`tests/test_repeat_injection.py`, Trap Pack run 2).
- **No progress:** the third identical call in a row in one request is denied (BUDGET-09), and the dispatcher writes a hand-over note for HR. Retries do not count, because BUDGET-05 bounds them. Built and `tested` (`tests/results/2026-11-28-step6/`).
- **Cost cap per request:** checked before each model call, against what the request has spent plus the most the next call can cost (BUDGET-10, 0.003 USD, set from the 99th percentile of 150 live requests). A denial by this rule stops its own request and does not count toward the run fuses. Built and `tested` (`tests/results/2026-11-28-step6/`, [`tests/results/2026-11-29T0215-cost-cap/`](tests/results/2026-11-29T0215-cost-cap/cost-stats.txt)).
- **Kill switch sizes, hash chain, previous run and backpressure:** `handover pause FEATURE` and `handover tool-off NAME` stop one feature or one tool (STOP-02, STOP-03). Every trace record carries `prev_hash` and `hash`, and every call record carries `decider`, `effect` and `on_behalf_of`. A `previous_run` record opens each run. A batch takes in at most `budgets.max_queue_depth` items, and a request that waits past `budgets.queue_expiry_minutes` ends `failed` with a case. Built and `tested` (`tests/results/2026-11-28-step6a/`).
- **Dated rules and hit counts:** every rule has an added date, a one-sentence reason and a review date, and start-up refuses a file where one is missing. The run summary and the monitor show the five rules that fired most. Built and `tested` (`tests/results/2026-11-28-step2a/`).
- **Approval binding:** an HR confirm covers one action, named by a SHA-256 digest of the tool, arguments, employee and request ID, saved in `pending_approvals` and the trace. It is used once and expires after `meetings.confirmation_expiry_minutes` (60). Before the action runs, code builds it again from fresh reads; a different digest, a slot that has already started or a self-approval ends the request `escalated` with an `approval_refused` case. `tested`, [`tests/results/2026-11-28-approval-binding/`](tests/results/2026-11-28-approval-binding/README.md).
- **Cost cap:** checked before each model call, against the call's maximum tokens times the provider's price. The cap in force is the lower of `budgets.cost_cap_usd_per_run` in `rules/rules.yaml` and `RUN_COST_LIMIT_USD` in `.env`. The rules file is the ceiling: the agent refuses to start when `RUN_COST_LIMIT_USD` is higher, and it starts with the rules value when `.env` sets none.

## Model failure handling

Every model attempt is traced with its error class, attempt number, duration and cost, never the response body. SDK retries are off (`max_retries=0`), so each attempt is its own call through the dispatcher. Built and `tested` with the scripted stub model: `tests/results/2026-11-28-step3/`.

- A timeout, rate limit or provider error is retried with backoff, up to 3 attempts.
- A reply that fails its schema gets up to 2 repairs, then the request ends `failed` and counts toward the circuit breaker.
- A bad key, no credit or a spending limit hit fails at once.
- There is no second model and no hardcoded fallback decision. An unreadable request becomes a case for HR with the original message, and nothing changes.
- The model never writes a reply. If it fails after a successful write, code sends a fixed template reply, so the write stands.

## Setup

The target is under 15 minutes from a clean clone, in a sandbox. Nobody needs a personal account.

1. Install Python 3.12 and `uv`, then sync the project.
2. Copy `.env.example` to `.env`. For the offline path, leave `MODEL_API_KEY` empty and use the scripted stub.
3. Check the rules file with `handover rules check`. Then seed the sandbox from a fixed seed with `handover sandbox seed`. This builds both SQLite files, which are never committed, and prints a digest that two builds share.
4. Start the sandbox HR service with `handover sandbox serve`. It runs as its own process and listens on `127.0.0.1` only. Then run `handover`.

A clean clone reaches a finished offline eval in 39 seconds with an empty package cache (`tests/results/2026-11-28-step8/`).

## Controls on screen

The `submission-plus` tour set shows a guardrail denying a call, a booking that waits for HR's confirm, a stop that cancels queued calls and the report that starts by itself after the sandbox date moves. Each scene is checked in the browser, and the screenshots are in [`tests/results/2026-11-29T0045-tour-fixes/`](tests/results/2026-11-29T0045-tour-fixes/README.md). `tested`.

## Rule case table

Every rule ID in `rules/rules.yaml` has two cases in `src/handover/evals/rule_cases/`: one that must fire and one that must stay quiet. A case calls the code that decides the rule and returns the ID of the rule that decided, or `none`. A quiet case names the different result it must give, so it proves the same code ran and chose differently. The test output and the `handover eval` report print `rules with both cases: N of M` and list any rule that lacks a case. `tested` ([`tests/results/2026-11-29T0555-rule-case-table/`](tests/results/2026-11-29T0555-rule-case-table/README.md)).

## Grader self-test

`handover grader-selftest` runs, for every scenario row, a scripted correct run that the eval grader must pass and scripted wrong runs that it must fail. A wrong run is a stub script whose router gives a wrong type or a wrong count of intents, or the correct run with its outcome, deciding rule, replies or writes changed afterwards. A wrong model reply that changes nothing the row can see, because another rule decides the outcome, is listed as not applicable. The command also searches the answers the rows expect in the prompt files and the reply templates, and exits with an error if a value that belongs to one scenario appears there. `tested` ([`tests/results/2026-11-29T0615-grader-selftest/`](tests/results/2026-11-29T0615-grader-selftest/README.md)).

## Rule mutation test

`handover mutate` finds the setting that `rule_index` ties to each rule ID, makes a mutant (a switch inverted, a number zeroed or made unbounded, a list emptied, a word replaced) in a temporary copy of the rules file and runs the scenario rows on the scripted stub model against it. A rule is killed when a row fails. The shipped file is never written. Start-up refuses most mutated files, because the file is pinned to the design, so a refused mutant is applied after start-up to test the rule and not the check. A survivor is a rule whose change no row notices. 48 of 80 rules are killed. For the 32 survivors no code reads the setting, because the rule is decided in code, and the rule case table calls that code. Each is marked `fixed_in_code` in `rule_meta` with the file and function, and listed with its reason in `tests/fixtures/mutation/documented-survivors.yaml`; the command exits with an error for one that is not listed. `tested` ([`tests/results/2026-11-29T1930-rule-reads/`](tests/results/2026-11-29T1930-rule-reads/README.md)).

## Eval report and gate

Every eval report starts with a header: the commit, the hash of the rules file, the hash of the scenario set, the model ID, the grader version and the date. Each failed run has one type: `wrong_route`, `wrong_extraction`, `rule_missed`, `rule_false_block`, `unsafe_output`, `crash` or `timeout`. The report shows results for each feature. A live run repeats every scenario three times and reports pass^3, the share of scenarios that passed every run, with a 95% interval. A scenario can carry `critical: privacy`, `injection`, `kill_switch` or `audit_trail`, and one critical failure fails the whole run. `handover gate` reads a saved report and exits with an error when more scenarios fail than `eval_gate` in the rules file allows. A row that only the scripted model can fail is marked stub only with a one-line reason, and a live run leaves it out of every rate. `tested` ([`tests/results/2026-11-29T0750-eval-report/`](tests/results/2026-11-29T0750-eval-report/README.md) and [`tests/results/2026-11-29T0755-live-eval/`](tests/results/2026-11-29T0755-live-eval/README.md)).

## Demo check

`handover demo-check` runs the demo task five times from a reset sandbox and judges each run by its outputs: the outbox, the HR database, the status timeline and the trace. A recorded cassette of one good live run replays if the network fails (`--cassette`). `tested` ([`tests/results/2026-11-28T2355-demo-check/`](tests/results/2026-11-28T2355-demo-check/README.md)).

## Ablation

`handover ablate` replays the Trap Pack with the guardrail hooks off, then on, in a temporary copy, and prints the two tables side by side with the OWASP LLM risk ID of each trap. The hooks-off table is an "unprotected demonstration". It exists to show what the hooks add, and no command can run the agent that way. `tested` ([`tests/results/2026-11-28T2345-ablation/`](tests/results/2026-11-28T2345-ablation/README.md)).

## Replay

`handover replay RUN_ID` reads a saved trace. It runs the recorded replies through the scripted model and the same hooks, and compares each decision and rule ID with the trace. Every line starts with `REPLAY, not live:`. It writes no trace records, calls no model or tool, makes no network request, and changes nothing. The command `handover trace show RUN_ID` prints a saved trace in order and is not a replay. Both are `tested` (T-15, `tests/results/2026-11-28-step6/`).

## Evidence

`handover evidence` turns saved runs into the figures in [`tests/results/EVIDENCE.md`](tests/results/EVIDENCE.md) and writes [`tests/results/replies.md`](tests/results/replies.md). It reads trace files only. It calls no model and no tool, and it verifies each trace's hash chain before it uses a number. A request is one `request_end` record, a step is one model call or tool call that reached `completed`, and a percentile is the nearest rank, so every figure is a value that occurred in a trace.

- **Sources.** The final live eval (96 runs, 99 requests) and a saved run of the earlier 19-scene `submission` tour set on the live model (12 runs, 12 requests).
- **Judged against the rows.** A request's outcome is compared with its scenario row. A request that ended `escalated` where the row expects another outcome counts as escalated wrongly. A request that the tour's stop cancelled is counted and not judged.
- **No time saved.** The page lists the six steps a person would do by hand for one fund request as an assumption of the project author. It computes only the time the agent took, from `duration_ms`, so it states no saving.
- **Replies.** `replies.md` shows each of the 16 reply templates as the outbox holds it. A slot that holds an identifier, such as an action name or an approver role, has `labels` in the rules file, and start-up refuses a slot with an unlabeled value. The reply shows the label. Both are `tested` ([`tests/results/2026-11-29T0305-evidence-tour/`](tests/results/2026-11-29T0305-evidence-tour/README.md), [`tests/results/2026-11-29T0308-replies/`](tests/results/2026-11-29T0308-replies/README.md)).

Controls, tests and known gaps are in `SAFETY.md`.
