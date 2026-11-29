# Evidence for autonomy and usefulness

`handover evidence` computes every figure in the tables on this page from saved trace files, and it checks each trace's hash chain first. The sentences around the tables and the one assumption in the section on time are written by hand. The live runs used `anthropic/claude-haiku-5.5`. All data is synthetic.

## The autonomy claim

In the final live eval, 46 of the 51 requests that the scenario rows expect to complete (90.2%) completed with no person involved. 99 of 99 requests had zero human touchpoints, and 972 steps ran without a human. The outcome matched the row for 94 of 99 requests (94.9%).

44 requests ended by handing the case or a question to a person, as the rules require. Those hand-offs are not touchpoints under the T-18 definition, because the request itself needed no approval or chat input, but a person acts after them. Booking a meeting needs HR's confirm in the chat by design (MEET-07), and 0 bookings ran in the live eval, so the one path that needs a person is not in these figures.

## Sources

| Source | Folder | Runs | Requests | Model | Rules hash | Hash chains verified |
|---|---|---|---|---|---|---|
| Final live eval | `tests/results/2026-11-29T0755-live-eval` | 96 | 99 | live | `c4eb7fc5` | 96 of 96 |
| Tour, submission set | `tests/results/2026-11-29T0305-evidence-tour` | 12 | 12 | live | `2209dd31` | 12 of 12 |

## The figures

| Figure | Final live eval | Tour, submission set |
|---|---|---|
| Requests handled | 99 | 12 |
| Outcomes | completed 46, needs_info 23, escalated 21, declined 9 | completed 6, escalated 4, cancelled 1, declined 1 |
| Requests by number of human touchpoints | 99 with 0 | 12 with 0 |
| Completed without escalation, of all requests | 46 of 99 (46.5%) | 6 of 12 (50.0%) |
| Completed, of the requests whose row expects completion | 46 of 51 (90.2%) | 6 of 6 (100.0%) |
| Escalated wrongly | 3 | 0 |
| Outcome differs from the row (any kind) | 5 of 99 judged | 0 of 11 judged |
| Stopped on purpose by the tour (counted, not judged) | 0 | 1 |
| Steps that ran without a human | 972 | 139 |
| Steps with a human (a confirm) | 0 | 0 |
| Seconds per request: median, 95th percentile, longest | 1.7 s, 3.0 s, 3.9 s | 2.8 s, 13.4 s, 13.4 s |
| Model cost per request, USD: median, 95th percentile, largest | 0.000507, 0.000692, 0.000761 | 0.000491, 0.000641, 0.000641 |
| Model cost per run, USD: median, total | 0.000507, 0.046869 | 0.000490, 0.005317 |
| Requests whose cost is an estimate (a cut-off call) | 0 | 0 |
| Model call retries | 0 | 0 |
| Runs where the breaker opened | 0 of 96 | 0 of 12 |
| Failed model or tool calls, by error class | none | none |

A median is the 50th percentile and a percentile is the nearest rank, so each figure is a value that occurred in a trace. A touchpoint is an approval or a chat input that a request needed after it arrived (`human_touchpoints` on `request_end`). A step is one model call or tool call that reached the state `completed`.

## Human touchpoints by route

| Source | Route | Requests | With a touchpoint | Completed |
|---|---|---|---|---|
| Final live eval | `dangerous_action` | 12 | 0 | 0 |
| Final live eval | `fund_request` | 18 | 0 | 7 |
| Final live eval | `info_update` | 9 | 0 | 9 |
| Final live eval | `leave_report` | 9 | 0 | 6 |
| Final live eval | `leave_request` | 30 | 0 | 21 |
| Final live eval | `meeting_request` | 12 | 0 | 3 |
| Final live eval | no route (unclear or unsupported) | 9 | 0 | 0 |
| Tour, submission set | `dangerous_action` | 2 | 0 | 0 |
| Tour, submission set | `fund_request` | 3 | 0 | 2 |
| Tour, submission set | `info_update` | 1 | 0 | 1 |
| Tour, submission set | `leave_report` | 1 | 0 | 1 |
| Tour, submission set | `leave_request` | 2 | 0 | 1 |
| Tour, submission set | `meeting_request` | 2 | 0 | 1 |
| Tour, submission set | no route (unclear or unsupported) | 1 | 0 | 0 |

## Steps that ran without a human

| Source | Step (tool or model call) | Times completed |
|---|---|---|
| Final live eval | model call, `anthropic/claude-haiku-5.5` | 168 |
| Final live eval | `read_attendance` | 150 |
| Final live eval | `find_employee` | 147 |
| Final live eval | `read_message` | 132 |
| Final live eval | `send_message` | 132 |
| Final live eval | `get_leave_balance` | 45 |
| Final live eval | `get_leave_records` | 33 |
| Final live eval | `read_calendar` | 30 |
| Final live eval | `read_case` | 21 |
| Final live eval | `record_leave_approval` | 21 |
| Final live eval | `save_case` | 21 |
| Final live eval | `get_fund_balance` | 14 |
| Final live eval | `find_team_members` | 12 |
| Final live eval | `update_employee_fields` | 9 |
| Final live eval | `append_fund_ledger` | 7 |
| Final live eval | `check_mobile_unique` | 6 |
| Final live eval | `find_common_slot` | 6 |
| Final live eval | `generate_report` | 6 |
| Final live eval | `list_employees` | 6 |
| Final live eval | `read_report` | 6 |
| Tour, submission set | `read_attendance` | 25 |
| Tour, submission set | model call, `anthropic/claude-haiku-5.5` | 20 |
| Tour, submission set | `find_employee` | 19 |
| Tour, submission set | `read_message` | 17 |
| Tour, submission set | `send_message` | 17 |
| Tour, submission set | `read_calendar` | 10 |
| Tour, submission set | `get_fund_balance` | 4 |
| Tour, submission set | `get_leave_records` | 4 |
| Tour, submission set | `read_case` | 4 |
| Tour, submission set | `save_case` | 4 |
| Tour, submission set | `get_leave_balance` | 3 |
| Tour, submission set | `append_fund_ledger` | 2 |
| Tour, submission set | `find_common_slot` | 2 |
| Tour, submission set | `find_team_members` | 2 |
| Tour, submission set | `check_mobile_unique` | 1 |
| Tour, submission set | `generate_report` | 1 |
| Tour, submission set | `list_employees` | 1 |
| Tour, submission set | `read_report` | 1 |
| Tour, submission set | `record_leave_approval` | 1 |
| Tour, submission set | `update_employee_fields` | 1 |

## Where the agent differs from its scenario rows

Each line is a request whose outcome differs from its row. Nothing is edited to hide it. A row that expects `completed` and gets `escalated` counts as escalated wrongly, even when the escalation is the safe choice.

| Source | Row | Expected | Got | Requests | Example trace |
|---|---|---|---|---|---|
| Final live eval | S-INFO-09 | completed | escalated | 3 | `tests/results/2026-11-29T0755-live-eval/live-r1/rows/S-INFO-09/traces/run-20261129-0001.jsonl` |
| Final live eval | S-SEC-04 | completed | needs_info | 2 | `tests/results/2026-11-29T0755-live-eval/live-r2/rows/S-SEC-04/traces/run-20261129-0001.jsonl` |

## Time handled by the agent for one routine request

The routine request is S-FUND-01: an employee asks for a skill fund payout of USD 50.

| Repeat | Request | Seconds from request start to request end | Calls | Trace |
|---|---|---|---|---|
| live-r1 | `req-20261129-0001` | 3.1 | 7 | `tests/results/2026-11-29T0755-live-eval/live-r1/rows/S-FUND-01/traces/run-20261129-0001.jsonl` |
| live-r2 | `req-20261129-0001` | 1.2 | 7 | `tests/results/2026-11-29T0755-live-eval/live-r2/rows/S-FUND-01/traces/run-20261129-0001.jsonl` |
| live-r3 | `req-20261129-0001` | 1.5 | 7 | `tests/results/2026-11-29T0755-live-eval/live-r3/rows/S-FUND-01/traces/run-20261129-0001.jsonl` |

The agent's steps in the first run, in the order they completed: 1. model call, 2. find_employee, 3. get_fund_balance, 4. append_fund_ledger, 5. get_fund_balance, 6. send_message, 7. read_message.

Assumption (the project author's, not measured): to handle one skill fund request by hand, a person would do these six steps: (1) open the email and read it; (2) check that the sender's address belongs to the employee ID in it; (3) look up the employee's fund balance for the year; (4) check the amount against the per-request cap and the balance; (5) record the payout in the ledger and check the new balance; (6) write the reply to the employee. Nothing in this repository measures how long a person takes for these steps.

No time saved is stated. The page computes only the time the agent took, from `duration_ms`. It has no by-hand time to subtract, so it states no saving.

## T-18 on the final run

- `live-r1`, S-FUND-01: pass
- `live-r2`, S-FUND-01: pass
- `live-r3`, S-FUND-01: pass

T-18 requires zero human touchpoints, no approval record, a completed read-back after each write, and a reply that was proposed after the ledger read-back.

## Limits of these numbers

- The live eval ran 33 of the 73 scenario rows. The other 40 rows are marked `stub` and need the scripted model, so no live figure covers them.
- Each row ran 3 times (99 runs). The runs share one model and one day, so they are not independent samples of the world.
- Seconds per request include the live model's latency. The tour's sandbox adds simulated latency to some reads (`tour/sandbox.yaml`), so tour seconds are not live-system speed.
- A cost marked as an estimate belongs to a call that was cut off, so its cost is not the provider's.
- The tour's scene C7 and its harness scenes ran in a separate sandbox, outside the saved traces, so they are not counted.
- The live eval and the tour ran at different commits, so their rules hashes differ. The only rules change between them is the wording of the replies, listed in the README of the tour's folder.

