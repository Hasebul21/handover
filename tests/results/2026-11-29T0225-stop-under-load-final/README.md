# Stop tests under load, final set

Run ID `2026-11-29T0225-stop-under-load-final`. Commit `f533660`, rules hash `7164732a...`, 2026-11-29, Asia/Dhaka (`header.json`). The scripted stub model makes the decisions, and the sandbox is slow on purpose.

| Test file | What it checks | Latencies (ms) |
|---|---|---|
| `tests/test_stop_under_load.py` | stop with a mixed fund and leave queue, three runs | 67, 90, 59 |
| `tests/test_stop_under_load_info.py` | stop with fund, leave and information requests | 72, 70, 52 |
| `tests/test_report_stop.py` | stop during a monthly report | 85, 25, 42 |
| `tests/test_switch_under_load.py` | pause a feature, switch a tool off, global stop | feature 88, 82, 54; global 89, 66, 54; tool 79, 61, 64 |
| `tests/test_stop_flag.py`, `tests/test_t8_t10_stop.py`, `tests/test_stop_command.py` | the stop flag and the command | not timed |

30 passed (`pytest-stop.txt`). The longest was 90 ms against the 2000 ms target. The Safety page kill switch tile reads these files.
