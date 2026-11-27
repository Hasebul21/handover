"""`hr-steward stop RUN_ID`: write the run's STOP file, then wait for the run to answer.

The run measures the stop latency, from the request to `stop_acknowledged`, and writes it
in its trace. This command prints that number. It is a measurement, not a promise.
"""

import time
from collections.abc import Callable
from pathlib import Path

from hr_steward.runtime.stopfile import RUN_ID, write_stop_request
from hr_steward.runtime.trace import TraceCorruptError, format_ts, read_trace

TARGET_MS = 2000
POLL_S = 0.05


def stop_command(
    traces_dir: Path,
    run_id: str,
    *,
    wait_s: float = 10.0,
    out: Callable[[str], None] = print,
) -> int:
    if not RUN_ID.match(run_id):
        out(f"hr-steward stop: {run_id!r} is not a run ID, such as run-20261128-0001")
        return 2
    trace = Path(traces_dir) / f"{run_id}.jsonl"
    if not trace.exists():
        out(f"hr-steward stop: no trace for {run_id} in {traces_dir}")
        return 2
    if _find(trace, "run_summary") is not None:
        out(f"hr-steward stop: {run_id} has already finished")
        return 1
    requested_at = write_stop_request(traces_dir, run_id)
    out(f"stop requested for {run_id} at {format_ts(requested_at)}")
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        ack = _find(trace, "stop_acknowledged")
        if ack is not None:
            latency = ack["latency_ms"]
            met = "met" if latency < TARGET_MS else "not met"
            out(
                f"stop latency: {latency} ms (target under {TARGET_MS} ms, {met}; "
                "measured, not promised)"
            )
            states = ", ".join(f"{k} {v}" for k, v in sorted(ack["final_states"].items()))
            out(f"calls the stop found: {states or 'none'}")
            if ack.get("unconfirmed"):
                out(f"not confirmed cancelled: {', '.join(ack['unconfirmed'])}")
            return 0
        if _find(trace, "run_summary") is not None:
            out(f"{run_id} ended before it acknowledged the stop")
            return 1
        time.sleep(POLL_S)
    out(f"no acknowledgement within {wait_s:g} s; the STOP file stays in place")
    return 2


def _find(trace: Path, control: str) -> dict | None:
    try:
        records = read_trace(trace).records
    except (OSError, TraceCorruptError):
        return None
    for record in records:
        if record.get("type") == "control" and record.get("control") == control:
            return record
    return None
