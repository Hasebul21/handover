"""The STOP file at traces/<run_id>/STOP: one way to stop a run from outside it.

`hr-steward stop RUN_ID` writes it as JSON with the moment of the request, so the run
measures its stop latency from the request, not from when its watcher noticed it. The
portal's Stop button and the tour script write the same file with their own source, so the
trace says who stopped the run. A STOP file made by hand, with any content, works too: its
time is the file's modification time.
"""

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

from hr_steward.runtime.trace import format_ts, utc_now

STOP_NAME = "STOP"
RUN_ID = re.compile(r"^run-\d{8}-\d{4}$")
WATCH_INTERVAL_S = 0.2
WRITERS = ("command", "portal", "tour")  # who may write a timed STOP file


def stop_path(traces_dir: Path, run_id: str) -> Path:
    if not RUN_ID.match(run_id):
        raise ValueError("not a run ID")
    return Path(traces_dir) / run_id / STOP_NAME


def write_stop_request(traces_dir: Path, run_id: str, source: str = "command") -> datetime:
    """Write the STOP file in one step, so the watcher never reads half of it."""
    if source not in WRITERS:
        raise ValueError(f"unknown stop source: {source}")
    path = stop_path(traces_dir, run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    requested_at = utc_now()
    body = json.dumps({"requested_at": format_ts(requested_at), "source": source})
    temporary = path.with_name(f".{STOP_NAME}.{os.getpid()}")
    temporary.write_text(body + "\n")
    os.replace(temporary, path)
    return requested_at


def read_stop_request(path: Path) -> tuple[str, datetime]:
    """The source and the moment of a stop request: `command`, `portal` or `tour` when one
    of them wrote the file, otherwise `stop_file` at the file's modification time."""
    try:
        data = json.loads(path.read_text())
        if isinstance(data, dict) and data.get("source") in WRITERS:
            moment = datetime.fromisoformat(str(data["requested_at"]).replace("Z", "+00:00"))
            if moment.tzinfo is not None and moment <= utc_now():
                return str(data["source"]), moment
    except (OSError, ValueError, KeyError):
        pass
    try:
        return "stop_file", datetime.fromtimestamp(path.stat().st_mtime, UTC)
    except OSError:
        return "stop_file", utc_now()
