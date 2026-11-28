# Demo check, cassette recorded again

Run ID `2026-11-29T0145-demo-check-rerecord`. Live model, 5 runs, 5 passed, USD 0.00025 each. The first run's replies are the new cassette in `tests/fixtures/cassettes/demo-fund.json`. The old cassette stopped matching because the request body carries `max_tokens`, which went from 200 and 400 to 1000. The header is in `header.json`, and the working tree held the limit change when this ran (`tracked_files_changed`). The cassette is committed at `6911bfd`.
