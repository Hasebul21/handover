"""Crash recovery, run on every start.

A run that crashed has no `run_summary`. For each such trace whose run lock is free, the
next start truncates the file to its last newline, marks every call with no final state
`unknown`, closes every open request as `failed`, and writes the summary with outcome
`failed` and `recovered: true`. A live run holds its lock, so it is never touched.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from handover.policy.stop_categories import stop_category
from handover.runtime.anchor import write_head
from handover.runtime.lifecycle import FINAL_STATES
from handover.runtime.runlock import RunLock, run_lock_path
from handover.runtime.summary import parse_ts, summarize
from handover.runtime.trace import TraceWriter, read_trace, utc_now

RUN_FILE_GLOB = "run-*.jsonl"
FINAL = {s.value for s in FINAL_STATES}
# Every call record names its effect, who it acts for and what decided it.
CARRIED_FIELDS = ("effect", "on_behalf_of", "decider")


@dataclass(frozen=True)
class Recovered:
    run_id: str
    unknown_calls: list[str]
    closed_requests: list[str]
    torn_bytes: int
    records: int = 0
    head_hash: str | None = None


def recover_unfinished(traces_dir: Path) -> list[Recovered]:
    """Recover every crashed run in the folder. A corrupt trace raises, so the start fails."""
    results = []
    for path in sorted(traces_dir.glob(RUN_FILE_GLOB)):
        run_id = path.name.removesuffix(".jsonl")
        lock = RunLock(run_lock_path(traces_dir, run_id))
        if not lock.try_acquire():
            continue  # the run is live
        try:
            result = recover_run(path, run_id)
        finally:
            lock.release()
        if result is not None:
            results.append(result)
    return results


def recover_run(path: Path, run_id: str) -> Recovered | None:
    contents = read_trace(path)
    records = contents.records
    if any(r["type"] == "control" and r.get("control") == "run_summary" for r in records):
        return None
    if contents.torn_bytes:
        os.truncate(path, contents.valid_bytes)

    last_state: dict[str, str] = {}
    request_of: dict[str, str] = {}
    carried: dict[str, dict] = {}
    for r in records:
        if r["type"] == "call":
            last_state[r["call_id"]] = r["state"]
            request_of[r["call_id"]] = r["request_id"]
            carried[r["call_id"]] = {k: r.get(k) for k in CARRIED_FIELDS}
    open_calls = sorted(c for c, s in last_state.items() if s not in FINAL)
    started = {r["request_id"] for r in records if r.get("control") == "request_start"}
    ended = {r["request_id"] for r in records if r.get("control") == "request_end"}
    open_requests = sorted(started - ended)
    ended_at = parse_ts(records[-1]["ts"]) if records else utc_now()

    next_seq = records[-1]["seq"] + 1 if records else 1
    # The chain goes on from the last complete record, after the torn tail is cut off.
    prev_hash = records[-1].get("hash") if records else None
    writer = TraceWriter.reopen(path, run_id, next_seq=next_seq, prev_hash=prev_hash)
    try:
        for call_id in open_calls:
            writer.append(
                {
                    "type": "call",
                    "call_id": call_id,
                    "request_id": request_of[call_id],
                    "state": "unknown",
                    **carried[call_id],
                    "recovered": True,
                    "result_summary": "no final state before the crash, marked on recovery",
                }
            )
        for request_id in open_requests:
            writer.append(
                {
                    "type": "control",
                    "control": "request_end",
                    "request_id": request_id,
                    "outcome": "failed",
                    "cause": "crash",
                    "stop_category": stop_category("failed", "crash", []),
                    "human_touchpoints": sum(
                        1
                        for r in records
                        if r.get("control") == "approval" and r.get("request_id") == request_id
                    ),
                }
            )
        summary = summarize(
            read_trace(path).records,
            outcome="failed",
            cause="crash",
            ended_at=ended_at,
            recovered=True,
        )
        summary["head_hash"] = writer.head_hash
        written = writer.append(
            {"type": "control", "control": "run_summary", **summary}, fsync=True
        )
        write_head(path, run_id, written["seq"], written["hash"])
    finally:
        writer.close()
    return Recovered(
        run_id=run_id,
        unknown_calls=open_calls,
        closed_requests=open_requests,
        torn_bytes=contents.torn_bytes,
        records=written["seq"],
        head_hash=written["hash"],
    )
