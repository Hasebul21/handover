# Outbox files for the reply page

Run ID `2026-11-29T0308-replies`. Commit `a3e8314`, rules hash `2209dd31...`, started on 2026-11-29 at 03:08, Asia/Dhaka (UTC+6). The header is in `header.json`.

`handover eval --model stub --save` ran all 73 scenario rows on the scripted model: 73 pass, 0 fail, model cost 0.000000 USD (`eval-stub.txt`, `eval-stub.json`). Each row's trace and outbox are in `rows/`. The `agent_state.db` file of each row was deleted to save space, and nothing else was changed.

[`tests/results/replies.md`](../replies.md) shows one outbox file for each of the 16 reply templates from these rows. The scripted model fills the same fixed templates as the live model, so the wording is the live wording. No row sends TPL-14 (the busy reply), so that page renders it from the template with synthetic values and says so.

`tests/test_template_labels.py::test_no_saved_reply_shows_a_code_identifier` reads all 105 outbox files here and fails on any word such as `not_stated` or `hr_y`.

## Wording fixes from reading the page as an employee

Each fix is in `rules/rules.yaml`, with a test that pins the new text.

1. TPL-08 and TPL-09 named the action as an identifier, such as `change_official_email_or_employee_id`, and TPL-08 named the approver as `hr_y`. They now say "change an official email address or an employee ID" and "HR Y".
2. TPL-08 said the requester "asked for an action on the dangerous-action list". It now says the action is one "that only a person may decide".
3. TPL-06 listed fields as `mobile_number` and `emergency_contact`. It now says "mobile number" and "emergency contact".
4. TPL-03 showed the reason category `not_stated`. It now says "not stated".
5. TPL-05 gave a number and no reason. It now says the request is "more than your remaining balance" and that the balance "has not changed".
6. TPL-10 said "confirm it in this chat". It now says "confirm its label, such as s1, in this chat".

Read and left as they are:

- TPL-03 is the longest reply, at 64 words. It goes to an approver and lists the three options for a leave shortfall.
- The `declined` phrase of TPL-12 says "HR can explain" and gives no reason, because one phrase serves several rules.
- Every reply ends with a reference and a rule ID. The rule ID is for audit, and the reply states its result before it.

Pins edited in existing tests: ten lines in `tests/test_before_after.py` and the line `reply_contains: mobile number` in `tests/fixtures/scenarios/S-INFO-03.yaml`.
