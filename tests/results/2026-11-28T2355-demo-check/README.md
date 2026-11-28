# Demo check and cassette

Run ID `2026-11-28T2355-demo-check`. Saved on November 28, 2026, Asia/Dhaka.

`handover demo-check` resets the sandbox in a temporary copy, runs the demo task (the fund request in S-FUND-01) end to end, and checks the outputs: the outbox file, the HR database, the status timeline, the trace and its hash chain. It never reads what the model said about the result. It runs the task five times and exits non-zero if any run fails.

| Folder or file | What it holds |
|---|---|
| `live/` | Five runs on the live model: 5 of 5 passed (USD 0.00125 in total). |
| `live-record/` | The one live run that was recorded as the cassette (`tests/fixtures/cassettes/demo-fund.json`): 1 of 1 passed. |
| `cassette/` | Five runs replayed from the cassette, with no key and no network: 5 of 5 passed. |
| `stub/` | Five runs on the scripted model: 5 of 5 passed. |
| `pytest-red.txt` | `tests/test_demo_check.py` before the command existed: 8 failed, 1 passed. |
| `pytest-green.txt` | The same tests after: 9 passed. |
| `pytest-full.txt` | The whole suite. |

## What the check reads

- **Outbox:** exactly one notice, TPL-04, to the employee.
- **HR database:** exactly one new ledger row for E011 of 5000 cents, and a remaining balance of 5000 cents.
- **Status timeline:** In progress, then Approved, read from the agent database.
- **Trace:** the request ended `completed` under FUND-06, the run ended `completed`, and `trace verify` accepts the hash chain and its anchors.
- **Exactly once:** one request, one write, one notice.

`tests/test_demo_check.py::test_a_wrong_output_fails_the_run_and_the_command_exits_non_zero` replays a cassette whose model reply says USD 70. The agent writes what it was told, the database check compares it with the task, and both runs fail with exit code 1.

## The cassette

`tests/fixtures/cassettes/demo-fund.json` holds the request and response of one good live run (anthropic/claude-haiku-5.5, November 28, 2026). A secret is masked before it is saved, and the file holds synthetic data only. A request is found by a hash of its messages, schema and limits with each prompt's random nonce taken out. A request the cassette never saw is refused as `bad_request`.
