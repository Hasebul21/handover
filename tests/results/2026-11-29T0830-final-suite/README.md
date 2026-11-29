# Final suite

Run ID `2026-11-29T0830-final-suite`. Saved on November 29, 2026, Asia/Dhaka. The commit is the one named in `header.json`.

| File | What it holds |
|---|---|
| `pytest-full.txt`, `pytest-exit.txt` | `uv run pytest` on the final commit, and its exit code. |
| `ruff.txt`, `ruff-format.txt` | `uv run ruff check .` and `uv run ruff format --check .`. |
| `earlier-run/` | The first run of the final suite, kept because it failed 2 tests. |

## The earlier run

The first run passed 2795 tests and failed 2, both in `tests/test_t17_key_scan.py` (the key scan, T-17). It found two things:

- A test I had written, `tests/test_eval_report.py`, held a made-up key as a literal in its source. The test now builds the value at run time. The scan still finds the old commit in history, so `config/keyscan-allow.yaml` lists that commit with its reason, as it does for the three older made-up keys.
- Git had started to abbreviate commit hashes to 8 characters, because the repository grew, so the three older allowed places (written with 7 characters) stopped matching. The scan now asks git for 7 characters, and `tests/test_key_scan_places.py` fails without that.

The second run is the saved result.
