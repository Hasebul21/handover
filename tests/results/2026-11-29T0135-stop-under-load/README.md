# Stop tests under load, before the fixes

Run ID `2026-11-29T0135-stop-under-load`. Commit `cf2a5d3`, rules hash `25ecf853...`, started 2026-11-29 at 01:30, Asia/Dhaka (`header.json`). The scripted stub model makes the decisions, and the sandbox is slow on purpose.

30 tests passed (`pytest-stop.txt`). The longest stop or switch was 100 ms against the 2000 ms target, over 18 measurements in `stop-under-load.json`, `stop-under-load-info.json`, `report-stop.json` and `switch-under-load/`.
