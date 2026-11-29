# Demo check after the hardening changes

Run ID `2026-11-29T0815-demo-check-final`. Saved on November 29, 2026, Asia/Dhaka. The header is in `header.json`.

`handover demo-check` still passes after the changes to the grader, the rules file, the info prompt example and the tour wait. Each mode runs the demo task (the fund request S-FUND-01) five times from a reset sandbox and judges each run by its outputs.

| Mode | Result | File |
|---|---|---|
| Scripted model | 5 of 5 runs passed | `demo-check-stub.txt`, `stub/` |
| Recorded cassette, no network | 5 of 5 runs passed | `demo-check-cassette.txt`, `cassette/` |
| Live model | 5 of 5 runs passed | `demo-check-live.txt`, `live/` |
