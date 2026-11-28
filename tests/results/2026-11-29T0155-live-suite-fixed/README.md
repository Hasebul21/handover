# Live suite, after the token limit fix

Run ID `2026-11-29T0155-live-suite-fixed`. Commit `6911bfd`, rules hash `25ecf853...`, model `anthropic/claude-haiku-5.5`, started 2026-11-29 at 01:53, Asia/Dhaka. The header is in `header-eval-live.json`.

The routing and extraction limits are 1000 tokens. The cost cap is still USD 0.02.

| File | What it holds |
|---|---|
| `live-r1/`, `live-r2/`, `live-r3/`, `eval-live-summary.txt` | three live repeats: 31 pass, 2 fail, 40 skipped each time |
| `eval-stub.json` | 73 of 73 on the stub |
| `trap-pack/` | the Trap Pack, live, 24 of 24 handled, no call cut off, with `trap-pack/chaos/` |
