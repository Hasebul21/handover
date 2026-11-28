# Cost per request and prefix-first prompts

Run ID `2026-11-28T2320-cost-prefix`. Saved on November 28, 2026, Asia/Dhaka. The scripted stub model makes the replayed decisions. One live routing call checked the real response fields.

| File | What it holds |
|---|---|
| `pytest-red.txt` | The new tests before the change: 15 failed, 15 passed. The passing ones check an order the prompts already had. |
| `pytest-green.txt` | The same tests after the change: 30 passed. |
| `pytest-full.txt` | The whole suite: 2150 passed, 1 failed. The failure is `tests/test_tour.py::test_a_real_tour_runs_the_unattended_scene_and_issues_a_real_stop`, which passes alone (3.86 s) and failed here because the stop landed between two calls under load. It is not caused by this change. |
| `ruff.txt` | `ruff check .`: clean. |
| `live-usage-fields.json` | The `usage` object of one live routing call (USD 0.0002663): field names and numbers only. |

## What was checked

- **Cost per request.** The run summary holds `cost_by_request` and `cost_per_request_usd` (the model cost of the run divided by the requests it handled). The Requests page shows each request's cost, the Safety page shows each run's cost per request, and the monitor's last line prints it.
- **Cached tokens.** A live response returns `usage.prompt_tokens_details.cached_tokens` and `cache_write_tokens`. The client reads the first one. The trace logs `tokens.cached` only when the provider returned the field, so a response without it logs nothing.
- **Prompt order.** `tests/test_prompt_snapshot.py` holds a snapshot of every prompt in `tests/snapshots/prompts/`. It checks that two different emails change only the end of a prompt, that the email is the last part before a fixed one-line reminder, that a retry hint comes before the email, that the repair prompt puts the schema before what varies, and that the request body lists the schema before the messages. The model receives no tools.
