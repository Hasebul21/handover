# Stop demo and daily summary, 30 Nov 2026

Saved from main after the stop-demo, daily summary and processed-mail changes were merged.

- `stop-demo.txt`: `uv run handover stop-demo`, exit 0. The temporary folder path is shortened to `<tmp>`.
- `daily-summary-dry-run.txt`: `uv run handover daily-summary --dry-run`, exit 0, on the repository's saved example traces. Nothing was sent or written.

Both ran on the scripted stub model, with no key and no network.
