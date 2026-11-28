# Cost per request and the cap

Run ID `2026-11-29T0215-cost-cap`. Made from the saved live traces of the live suite, the Trap Pack and the kill check (`cost-stats.txt`).

| | Old | New |
|---|---|---|
| Cost cap per request (BUDGET-10, `rules/rules.yaml`) | USD 0.02 | USD 0.003 |
| Rules hash | `25ecf853...` | `7164732a...` |

After the token limit fix, over 150 live requests: mean USD 0.000421, 99th percentile USD 0.000733, highest USD 0.000737. The check value, which is what the request has spent plus the most the next call can cost, was USD 0.001436 at the 99th percentile and USD 0.001461 at most. The new cap is twice that 99th percentile, rounded up.

| File | What it holds |
|---|---|
| `cost-stats.txt` | the percentiles after the fix and before it |
| `pytest-red.txt`, `pytest-green.txt` | `tests/test_request_cost_cap.py` before and after the new cap |
| `pytest-fuses-red.txt`, `pytest-fuses-green.txt` | `tests/test_request_cap_fuses.py` before and after BUDGET-10 stopped counting toward the run fuses |

Total model cost of the live runs in this set, from the traces: USD 0.198. About USD 0.02 more went to token probes that no trace holds, an estimate from token counts.
