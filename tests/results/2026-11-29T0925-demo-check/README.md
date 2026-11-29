# Demo check after the hardening changes

Run ID `2026-11-29T0925-demo-check`. Saved on November 29, 2026, Asia/Dhaka, at commit `602da7e` and the files changed after it (the docs and the Trap Pack results). `handover demo-check` still passes after the new scenarios, the output text check and the cost cap case. Each mode runs the demo task (the fund request S-FUND-01) five times from a reset sandbox and judges each run by its outputs.

| Mode | Result | File |
|---|---|---|
| Scripted model | 5 of 5 runs passed | `demo-check-stub.txt`, `stub/` |
| Recorded cassette, no network | 5 of 5 runs passed | `demo-check-cassette.txt`, `cassette/` |
| Live model | 5 of 5 runs passed | `demo-check-live.txt`, `live/` |
