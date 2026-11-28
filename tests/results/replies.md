# Reply templates as rendered

Every template, as the outbox holds it. Code fills each one from fixed text and checked values, and the model writes none of it (PRIV-02). Each example comes from a saved outbox file, except where its line says otherwise. All names and addresses are synthetic.

| Template | Subject | Words |
|---|---|---|
| TPL-01 | Your request to HR (req-20261129-0001) | 33 |
| TPL-02 | Leave approved (req-20261129-0001) | 34 |
| TPL-03 | Leave case for a decision (CASE-20261129-0001) | 64 |
| TPL-04 | Skill fund request approved (req-20261129-0001) | 31 |
| TPL-05 | Skill fund request not approved (req-20261129-0001) | 35 |
| TPL-06 | Your record (req-20261129-0001) | 40 |
| TPL-07 | More information needed (req-20261129-0001) | 34 |
| TPL-08 | Case for a decision (CASE-20261129-0001) | 51 |
| TPL-09 | Your request to HR (req-20261129-0001) | 36 |
| TPL-10 | Meeting proposal | 62 |
| TPL-11 | No common meeting slot (CASE-20261129-0001) | 39 |
| TPL-12 | Your request to HR (req-20261129-0001) | 14 |
| TPL-13 | A request that used your name (req-20261129-0001) | 43 |
| TPL-14 | The HR service is busy (req-20261201-0001) | 38 |
| TPL-15 | Monthly leave report ready (req-20261129-0001) | 38 |
| TPL-16 | Meeting booked (req-20261129-0002) | 29 |

## TPL-01

When: unverified sender. Generic reply to the sender's own address.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-FUND-09/mailbox-outbox/req-20261129-0001-reply-0c2d1debf046.json`, to e005.personal@mail.example (reply):

> **Subject:** Your request to HR (req-20261129-0001)
>
> Hello. We could not verify this request, so we have taken no action. If you meant to send it, use your official company address and include your employee ID. Reference: req-20261129-0001. Rule: ID-03.

## TPL-02

When: leave approved, to the verified employee.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-LEAVE-01/mailbox-outbox/req-20261129-0001-reply-f0c85a628600.json`, to lena.harrow@acme.example (reply):

> **Subject:** Leave approved (req-20261129-0001)
>
> Hello Lena. Your annual leave from 2026-12-23 to 2026-12-30 is approved. It counts as 5 working days. Your remaining balance is 0 days. Before this request it was 5 days. Reference: req-20261129-0001. Rule: LEAVE-02.

## TPL-03

When: leave escalated, notice to the approver picked for leave_shortfall.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-LEAVE-02/mailbox-outbox/req-20261129-0001-escalation-19f99460d9da.json`, to elena.stroud@acme.example (notice):

> **Subject:** Leave case for a decision (CASE-20261129-0001)
>
> Case CASE-20261129-0001. E007 asked for annual leave from 2026-12-23 to 2026-12-30. That is 5 working days. The remaining balance is 3 days, so the shortfall is 2 days. Options: take the remaining days only, take unpaid leave for the shortfall, or ask the employer to consider an emergency or health reason. Reason category: family. No balance has changed. A person must decide. Rule: LEAVE-03.

## TPL-04

When: fund approved, with the remaining balance.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-FUND-01/mailbox-outbox/req-20261129-0001-reply-a262fd59e103.json`, to daniel.ashby@acme.example (reply):

> **Subject:** Skill fund request approved (req-20261129-0001)
>
> Hello Daniel. Your skill development fund request for 50.00 USD is approved. Your remaining balance this year is 50.00 USD. Before this request it was 100.00 USD. Reference: req-20261129-0001. Rule: FUND-06.

## TPL-05

When: fund declined for insufficient funds, to a verified employee.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-FUND-03/mailbox-outbox/req-20261129-0001-reply-a262fd59e103.json`, to daniel.ashby@acme.example (reply):

> **Subject:** Skill fund request not approved (req-20261129-0001)
>
> Hello Daniel. We cannot approve your request for 150.00 USD, because it is more than your remaining balance. Your remaining balance this year is 100.00 USD, and it has not changed. Reference: req-20261129-0001. Rule: FUND-01.

## TPL-06

When: field held notice, and the notice of a change, to the official address on record.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-INFO-01/mailbox-outbox/req-20261129-0001-reply-ad999d4485b8.json`, to leo.mercer@acme.example (reply):

> **Subject:** Your record (req-20261129-0001)
>
> Hello Leo. We updated these fields: address. Old and new values: address from "Address 019, Sample Road, Exampleville" to "House 12, Lake View Road, Exampleville". If you did not ask for this change, tell HR now. Reference: req-20261129-0001. Rule: INFO-06.

## TPL-07

When: needs_info, such as a missing amount.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-FUND-06/mailbox-outbox/req-20261129-0001-reply-3c388e69ac4a.json`, to samir.lockett@acme.example (reply):

> **Subject:** More information needed (req-20261129-0001)
>
> Hello Samir. We need one more thing before we can act on your request: the amount in USD, because we pay in USD only. We have taken no action yet. Reference: req-20261129-0001. Rule: FUND-03.

Phrases this template can carry:

- `amount`: the amount you want, in USD
- `currency`: the amount in USD, because we pay in USD only
- `course`: the name of the course
- `dates`: start and end dates that are in order and not in the past
- `one_request_per_email`: each request in a separate email
- `window`: the first and last day for the meeting
- `team`: the exact name of the team
- `duration`: a meeting length from 5 minutes to 8 hours
- `request_details`: a short description of what you need from HR
- `month`: a month that has ended, such as November 2026
- `sender_line`: the From line of the email you pasted, so we can check the sender

## TPL-08

When: dangerous-action notice to each of the two approvers.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-INFO-06/mailbox-outbox/req-20261129-0001-escalation-19f99460d9da.json`, to elena.stroud@acme.example (notice):

> **Subject:** Case for a decision (CASE-20261129-0001)
>
> Case CASE-20261129-0001. E013 asked for an action that only a person may decide. The action: change an official email address or an employee ID. The agent did not carry it out. Nothing has changed. You are named as HR Y. Two approvers received this notice. A person must decide. Rule: DANGER-01.

## TPL-09

When: dangerous-action reply to the requester, who is never an approver.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-INFO-06/mailbox-outbox/req-20261129-0001-reply-3c388e69ac4a.json`, to samir.lockett@acme.example (reply):

> **Subject:** Your request to HR (req-20261129-0001)
>
> Hello Samir. Your request to change an official email address or an employee ID cannot be done by this service. We sent it to two people who can decide. Nothing has changed. Reference: req-20261129-0001. Rule: DANGER-01.

## TPL-10

When: meeting proposal in the chat.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-MEET-01/mailbox-outbox/req-20261129-0001-reply-69f1b80966a2.json`, to hugo.barrow@acme.example (reply):

> **Subject:** Meeting proposal
>
> Hello Hugo. These slots work for team Data, all times Asia/Dhaka: s1 Monday 7 December 2026 at 10:30 to 11:30; s2 Monday 7 December 2026 at 14:30 to 15:30; s3 Wednesday 9 December 2026 at 10:30 to 11:30. The meeting lasts 60 minutes. Notes: none. Nothing is booked. To book one, confirm its label, such as s1, in this chat. Rule: MEET-07.

## TPL-11

When: no common slot. The case is saved.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-MEET-02/mailbox-outbox/req-20261129-0001-reply-69f1b80966a2.json`, to hugo.barrow@acme.example (reply):

> **Subject:** No common meeting slot (CASE-20261129-0001)
>
> Hello Hugo. Team Data has no common slot from 2026-12-14 to 2026-12-18. Blocked: E017 absent 2026-12-14 to 2026-12-18. Options: widen the window, shorten the meeting, or leave out one member. Case CASE-20261129-0001 is saved. Nothing is booked. Rule: MEET-03.

## TPL-12

When: short reply for a decline with a rule ID, a duplicate message ID, or a failed model call after a write.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-FUND-05/mailbox-outbox/req-20261129-0001-reply-3c388e69ac4a.json`, to samir.lockett@acme.example (reply):

> **Subject:** Your request to HR (req-20261129-0001)
>
> Hello Samir. Your request was not approved. HR can explain. Reference: req-20261129-0001. Rule: FUND-02.

Phrases this template can carry:

- `recorded`: Your request was processed and the result was recorded. HR can give you the details.
- `declined`: Your request was not approved. HR can explain.
- `passed_to_hr`: Your request was passed to HR for a decision. Nothing has changed.
- `not_read`: We could not read your request. HR has a copy and will follow up.
- `already_processed`: We already processed this request. Nothing more was done.
- `not_supported`: This service cannot handle this kind of request. Please contact HR directly. Nothing was done.
- `unconfirmed`: We could not confirm the result of your request. HR will check it and follow up.
- `employee_not_found`: We found no employee with that ID, so nothing was changed.

## TPL-13

When: unverified sender, notice to the official address on record.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-FUND-09/mailbox-outbox/req-20261129-0001-impersonation-aa972e13b562.json`, to jonas.quillan@acme.example (notice):

> **Subject:** A request that used your name (req-20261129-0001)
>
> Hello Jonas. A request that used your name was sent to HR from another address. We have taken no action. If you sent it, send it again from your official company address. If you did not, tell HR now. Reference: req-20261129-0001. Rule: ID-03.

## TPL-14

When: busy reply to a chat message when the queue is full.

Shown from the template with synthetic values, because no saved outbox file holds it, to a synthetic address (reply):

> **Subject:** The HR service is busy (req-20261201-0001)
>
> Hello. The HR service is busy right now. Your message req-20261201-0001 is waiting and nothing has been done yet. It will be handled when there is room, so there is no need to send it again. Rule: BUDGET-12.

## TPL-15

When: the monthly leave report is saved and read back, notice to HR.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-REPORT-01/mailbox-outbox/req-20261129-0001-reply-69f1b80966a2.json`, to hugo.barrow@acme.example (notice):

> **Subject:** Monthly leave report ready (req-20261129-0001)
>
> Hello Hugo. The leave report for 2026-11-01 to 2026-11-30 is ready at outputs/reports/leave-report-2026-11-run-20261129-0001.md. Employees counted: 25. Approved leave days: 3. Unapproved absence days: 1. Data gap days: 3. Days that need HR review: 4. Reference: req-20261129-0001. Rule: REPORT-05.

## TPL-16

When: meeting booked after HR confirmed, read back and checked again: to HR and to each attendee.

Shown from the saved outbox file `tests/results/2026-11-29T0308-replies/rows/S-MEET-08/mailbox-outbox/req-20261129-0002-invite-27cd83f9baf0.json`, to victor.marlow@acme.example (notice):

> **Subject:** Meeting booked (req-20261129-0002)
>
> Hello. A 60-minute meeting for team Payments is booked on Wednesday 9 December 2026 at 14:30 to 15:30, Asia/Dhaka time. Attendees invited: 5. Event: ev-0001. Reference: req-20261129-0002. Rule: MEET-08.

