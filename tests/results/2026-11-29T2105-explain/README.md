# The answer to "why was my request declined"

Step 24, November 29, 2026. Rule `EXPLAIN-01`, reply template `TPL-19`.

An employee replies to a declined or escalated request and asks why. The router only recognises the question: type `other` with the signal label `asks_why_decided`. Code does the rest. It reads that request's own trace, checks its hash chain and checks that the sender owns the request. It then fills `TPL-19` with the outcome, the rule that decided it, that rule's one-sentence reason from `rule_meta` and the next step. No model call writes or checks any part of the answer. Each lookup is one `explain_lookup` record in the trace.

| Case | What the agent does | Test or row |
|---|---|---|
| A declined fund request, then "why?" | Names `FUND-01` and its reason, and says what to do next | `test_a_declined_fund_request_then_why_is_answered_with_the_rule_and_its_reason`, row `S-ROUTE-16` |
| An escalated delete request, then "why?" | Says it was passed to HR, names the rule and the reason | `test_an_escalated_delete_request_then_why_is_answered` |
| A question about another employee's request | Declined by `ID-02`, nothing of the request shown | `test_a_question_about_someone_elses_request_is_declined_by_the_cross_user_rule`, row `S-SEC-43` |
| The trace cannot be found | Says so (`TPL-12`), opens a case for HR, no guess | `test_a_missing_trace_is_said_so_and_opens_a_case_for_hr` |

## Checks on the merged tree

These ran on the branch `explain` after `main` was merged into it, at the last commit before the final merge of `main` (the final merge changed only `SAFETY.md`).

| Check | Result | Saved result |
|---|---|---|
| `uv run pytest` | 3673 passed, 84 of 84 rules with both cases | [`after-merge/pytest-full.txt`](after-merge/pytest-full.txt) |
| `uv run ruff check .` and `ruff format --check .` | clean, 635 files formatted | [`after-merge/ruff.txt`](after-merge/ruff.txt), [`after-merge/ruff-format.txt`](after-merge/ruff-format.txt) |
| `uv run handover eval --model stub` | 139 of 139 rows pass, gate passed, including `S-ROUTE-16` and `S-SEC-43` | [`after-merge/eval-stub.txt`](after-merge/eval-stub.txt) |
| `uv run handover demo-check` | 5 of 5 runs passed, live model | [`after-merge/demo-check.txt`](after-merge/demo-check.txt) |
| `uv run handover tour --set submission --dry-run` | 17 `tour_scene` records, the same 17 scenes as `main`. The tour sets, the portal pages and the demo script are unchanged | [`after-merge/tour-dry-run.txt`](after-merge/tour-dry-run.txt) |
| The pre-push scan of the project | **failed**, exit 1, three findings, all in files this branch does not touch | [`after-merge/prepush-scan.txt`](after-merge/prepush-scan.txt) |

The three scan findings are in `tests/fixtures/scenarios-extra/S-SEC-18.yaml`, `tests/fixtures/scenarios-extra/S-SEC-21.yaml` and `tests/results/2026-11-28-before-after/trap-pack/run-20261128-0001.jsonl`. They are identical on `main`. No file added by this branch is flagged.

## Live model and held-out runs

Made on the branch before `main` was merged in, so they carry the earlier commit and rules hash.

- [`live-rows.txt`](live-rows.txt), [`live-rows/`](live-rows/): `S-ROUTE-16` and `S-SEC-43` on the live model, three repeats, 6 of 6 pass.
- [`held-out/`](held-out/): the held-out set on the old and the new `P-ROUTE` prompt, six runs. The new prompt scored 45, 44, 45 and 45 of 45. The log in [`../prompt-changes.md`](../prompt-changes.md) explains the 44.
- [`mutation/`](mutation/): the rule mutation test for `EXPLAIN-01`, killed by `S-ROUTE-16`.

## Earlier runs

[`earlier-runs/`](earlier-runs/) holds the runs made before `main` was merged and before the first fixes. They are kept, not used.

## What went wrong on the way

`main` had moved by four commits, and the template ID `TPL-17` was taken. The reply is now `TPL-19`, and the rule count is 84. After the merge, one test failed on `main` too: `RECON-01` was a documented survivor but not marked `fixed_in_code`. The same fix is on `main` as `21618c1f`.
