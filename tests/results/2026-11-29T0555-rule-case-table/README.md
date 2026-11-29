# Rule case table

Run ID `2026-11-29T0555-rule-case-table`. Saved on November 29, 2026, Asia/Dhaka. The header is in `header.json`.

Every rule ID in `rules/rules.yaml` has two cases: one that must fire and one that must stay quiet. A case calls the code that decides the rule and gives back the ID of the rule that decided, or `none`. A fire case must give its own rule ID. A quiet case must give a named different result, so it proves the same code ran and chose differently.

| File | What it holds |
|---|---|
| `pytest-red.txt` | `tests/test_rule_case_table.py` before any case existed: 0 of 79 rules had both cases, and the test listed every rule ID. |
| `pytest-full.txt` | The whole suite after the change, with `pytest-exit.txt` holding its exit code. The line `rules with both cases: 79 of 79` is printed at the end of the run. |
| `ruff.txt` | `uv run ruff check .` after the change. |
| `rule-case-table.md` | Every case: the rule, fire or quiet, how the case reaches the decision, the result it must give and the result it gave. |

## How the cases reach the decision

Of the 158 cases, 36 call a policy hook, 66 call the function that owns the rule (or a real dispatcher run in a temporary folder), and 56 run a whole request through the real loop on the scripted stub model. A request-level case reads the first rule of the request's `request_end` record, or the rule of a denied call, because a rule that was only checked and passed is not a decision.

## Where a case checks a property

A few rules have no single piece of code that decides them. Their cases call the closest real code and say so in `rule-case-table.md`:

- **REPORT-09, LEAVE-08, PRIV-03:** the case checks the property. No absence note reaches a report, no diagnosis word reaches a case file or a mail, and the prompt of one request holds nothing of another.
- **DANGER-02, DANGER-03, ID-05, REPORT-04, REPORT-05, REPORT-08, ROUTE-06:** the function returns data and not a rule ID, so the case maps the change the rule makes to the rule ID.

## Choices

- No rule changed and no existing test changed. The cases live in `src/handover/evals/rule_cases/`, so `handover eval` can print the same line the tests print.
- The `handover eval` report prints `rules with both cases: N of M` and saves it with the rules that lack a case.
