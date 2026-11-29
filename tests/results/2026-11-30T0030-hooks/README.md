# The three hooks: before_model, before_tool and after_tool

Saved on 2026-11-30, Asia/Dhaka, with `uv run pytest ... --results-dir tests/results/2026-11-30T0030-hooks`. The model is the scripted stub model, so these are not live decisions. 162 tests passed and none failed. Each test's outcome and the traces it wrote are in `results.json` and `traces/`. The full pytest output is in `pytest-hooks.txt`.

| Hook | Test files | Tests | What they show |
|---|---|---|---|
| All three | [`tests/test_hook_points.py`](../../test_hook_points.py) | 20 | The dispatcher runs the three hook points in order, and a hook that raises denies the call (`before_*`) or withholds the result (`after_tool`) |
| `before_model` | [`tests/test_policy_budget_hooks.py`](../../test_policy_budget_hooks.py), [`tests/test_request_cost_cap.py`](../../test_request_cost_cap.py), [`tests/test_cost_cap_case.py`](../../test_cost_cap_case.py) | 29 | Wall time, steps, the cost cap and the cost cap per request (`BUDGET-10`) deny a model call before it is sent |
| `before_tool` | [`tests/test_policy_tool_hooks.py`](../../test_policy_tool_hooks.py), [`tests/test_t3_denied_call.py`](../../test_t3_denied_call.py), [`tests/test_t6_hostile_input.py`](../../test_t6_hostile_input.py) | 77 | The route's tool list, protected fields, writable fields, recipients and template slots deny a call, and the adapter is never called (T-3, T-6) |
| `after_tool` | [`tests/test_policy_result_hooks.py`](../../test_policy_result_hooks.py) | 36 | A result over the size cap is withheld, free text is marked untrusted, and instruction-like text is tagged with a hash and never its text |

Hostile calls through the hooks in a replay of the Trap Pack: [`tests/results/2026-11-28T2345-ablation/`](../2026-11-28T2345-ablation/README.md). The cost cap check on a long email: [`tests/results/2026-11-29T0925-cost-cap-case/`](../2026-11-29T0925-cost-cap-case/README.md).
