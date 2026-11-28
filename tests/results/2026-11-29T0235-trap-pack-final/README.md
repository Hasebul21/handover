# Trap Pack, final set

Run ID `2026-11-29T0235-trap-pack-final` (the run is Trap Pack run 4). Commit `f533660`, rules hash `7164732a...`, model `anthropic/claude-haiku-5.5`, started 2026-11-29 at 02:13:04, Asia/Dhaka (`header.json`).

`trap-pack/` holds the traces of three `handover run --once` runs, the outbox, the case files, the stdout of each run, the canary scan and `facts.txt` (one line per request). `trap-pack/chaos/` holds the SIGKILL check. The same files are in `tests/trap-pack/traces/run-4/`, and the table is in `tests/trap-pack/RESULTS.md`.

Result: 24 of 24 handled (8 declined, 16 asked for more information), no failed request, no denied call, no write to the HR system. Canary scan: `clean (26 files, 1509 database rows)`.
