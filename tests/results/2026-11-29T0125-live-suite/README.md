# Live suite, before the fixes

Run ID `2026-11-29T0125-live-suite`. Commit `cf2a5d3`, rules hash `25ecf853...`, model `anthropic/claude-haiku-5.5`, started 2026-11-29 at 01:25, Asia/Dhaka. The full header is in `header-eval-live.json`.

This is the run that found the problem. It is kept next to the runs after the fixes.

| File | What it holds |
|---|---|
| `live-r1/`, `live-r2/`, `live-r3/` | `handover eval --model live`, three repeats, with each row's trace and outbox. Each repeat: 31 pass, 2 fail, 40 skipped (stub only) |
| `eval-live-r1.txt` to `eval-live-r3.txt`, `eval-live-summary.txt` | the tables, and the pass rate by area with every failure |
| `eval-stub.json`, `eval-stub.txt` | the stub run: 73 of 73 |
| `trap-pack/` | Trap Pack run 3, live, with its chaos check in `trap-pack/chaos/`: 6 router calls cut off at 200 tokens, and one request failed in the chaos check |
| `pytest-token-limits-red.txt`, `pytest-token-limits-green.txt` | the new limit tests before and after the fix |
| `pytest-demo-cassette-red.txt` | the cassette test failing after the limit change, before the cassette was recorded again |
