# Step 6a results: safety extras

Saved by `uv run pytest -s --results-dir tests/results/2026-11-28-step6a` over the tests in the following table, on November 28, 2026.
The model is the scripted stub model, so these are not live decisions. Outcomes: 45 passed, 0 failed. Each test's run IDs and traces are in `results.json` and `traces/`. The full output is in `pytest-output.txt`.

| Control | Tests | Outcome | Where to look |
|---|---|---|---|
| Kill switch at three sizes under load (STOP-01, STOP-02, STOP-03) | 3 | passed | `switch-under-load/global.json`, `feature.json`, `tool.json`, and `switch-under-load/<size>/run-1` to `run-3`: the flip output, the monitor, the replay, `trace verify` and the trace |
| Feature and tool switches, unit level | 5 | passed | traces for `test_kill_switch_sizes.py` |
| Hash chain and `trace verify` (T-19) | 14 | passed | `trace-verify/verify.json`: the untouched run and each tampering, with the `seq` it names |
| `decider`, `effect` and `on_behalf_of` on call records | 4 | passed | traces for `test_call_record_fields.py` |
| Previous-run summary after `SIGKILL` | 1 | passed | `previous-run/`: the run output, the monitor, both traces |
| Backpressure: queue depth and queue expiry (BUDGET-12, BUDGET-13) | 2 | passed | `backpressure/queue-full.json`, `backpressure/queue-expired.json` and the traces |
| Step 6 tests run again on the changed code: stop under load, T-4, T-11, T-15 | 16 | passed | `stop-under-load.json`, `pytest-output.txt` |

## The kill switch at three sizes, three runs in a row each

Two fund requests and a leave request, with the served sandbox's fund endpoints slow (5000 ms). Each switch was flipped from outside the run while one fund balance read was active and calls waited behind it. A fresh workspace was used for each size.

| Size | Command | Rule | Run | Active call cancelled | Queued calls cancelled | `switch_latency_ms` |
|---|---|---|---|---|---|---|
| Global | `hr-steward stop RUN_ID` | STOP-01 | 1 | c-0003 | c-0004, c-0005 | 43 |
| Global | | | 2 | c-0003 | c-0004, c-0005 | 29 |
| Global | | | 3 | c-0003 | c-0004, c-0005 | 11 |
| Feature | `hr-steward pause fund` | STOP-02 | 1 | c-0003 | c-0004, c-0005 | 59 |
| Feature | | | 2 | c-0003 | c-0004, c-0005 | 54 |
| Feature | | | 3 | c-0003 | c-0004, c-0005 | 38 |
| Tool | `hr-steward tool-off get_fund_balance` | STOP-03 | 1 | c-0003 | c-0005 | 61 |
| Tool | | | 2 | c-0003 | c-0005 | 41 |
| Tool | | | 3 | c-0003 | c-0005 | 48 |

In every run, no fund call started after the flip, no fund write happened, the replay matched every decision with 0 differences, and `trace verify` passed against the `.head` file and the agent database. With the tool switched off, only the queued read of that tool is cancelled by STOP-03. The queued ledger write behind it is withdrawn when its plan stops. After the three runs of each size, the switch was undone and a last run with no fault handled each of the three messages exactly once.

The target is under 2 seconds. It is measured, not promised. The latency runs from the flip time written by the command to the last call the switch stopped, so it includes the watcher's poll interval.

## Hash chain (T-19)

`trace verify` on a real S-FUND-01 run, then on four tampered copies:

| Case | Output |
|---|---|
| Untouched | `OK`, 55 records, anchors: the `.head` file and the agent database |
| A changed middle record | `BROKEN at seq 28: the hash does not match the record's content` |
| A deleted record | `BROKEN at seq 6: seq 6 is missing or out of order (found seq 7)` |
| Two records in swapped order | `BROKEN at seq 6: seq 6 is missing or out of order (found seq 7)` |
| A forged record appended | `BROKEN at seq 56: a record follows the head anchored in the .head file (seq 55)` |

The unit tests also show a forged record with a valid recomputed hash, a rewritten `.head` file caught by the database anchor, a run cut short with its anchor deleted, a torn last line tolerated, and crash recovery continuing the chain.

## Previous-run summary

The run was killed with `SIGKILL` while a fund read was active. The next run printed this as its first line, and the monitor printed it first too:

```text
previous run run-20261128-0001 ended failed after a crash, recovered: 3 calls recovered as unknown (3 unknown in all), 3 emails left unprocessed, 1 claims open
```

## Backpressure

- Queue depth: with `max_queue_depth` set to 2 for the test, the first run took in two emails. The third stayed unmarked in the inbox, the listed HR user's chat message got one TPL-14 busy reply, and a chat file from a user who is not on the HR list got none. The next run took the rest in, and the busy reply was not sent again.
- Queue expiry: the loop's clock was moved 31 minutes forward while the first request held a slow call open. The two requests behind it ended `failed` with cause `queue_expired` and BUDGET-13 after 1863 seconds of waiting, each with a case for HR and the status label Failed. They made no model call, and a later run did not take them in again.

## What these results do not show

- No live model call ran in this step.
- The latencies were measured with the stub model and a slow sandbox read, not during a live model call.
- The hash chain is not keyed. Someone who can rewrite the trace, the `.head` file and the agent database together can rewrite a run without detection. The chain shows edits made to the trace alone.
- The queue depth and the expiry were tested with lowered values and a moved clock, not with 20 items or a 30-minute wait.
