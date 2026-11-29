"""The `previous_run` control record, written at the start of every loop run.

It says what the run before this one left behind, from the last trace and the agent
database: how many calls ended `unknown`, how many of those crash recovery marked, and how
many emails that run left in the inbox. A handled email is moved to mailbox/processed/, so
the inbox holds only mail no run has finished. The monitor prints it as its first line, and the run
summary and the `handover run` output repeat it, so HR sees a crash before anything else.
"""

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from handover.runtime.trace import TraceCorruptError, read_trace
from handover.state import AgentState


def previous_run_fields(
    traces_dir: Path, current_run_id: str, state: AgentState, emails_waiting: Sequence[float]
) -> dict[str, Any]:
    """The fields of the `previous_run` record. `emails_waiting` holds the write time of each
    mail file in the inbox that no run has finished when this run starts.

    With no earlier run, every waiting email counts. Otherwise only an email that was already
    there when the previous run started counts as left unprocessed. One written after that,
    such as a request dropped between two runs, is new mail, not something a run left."""
    earlier = sorted(p for p in Path(traces_dir).glob("run-*.jsonl") if p.stem != current_run_id)
    open_claims = state.query("SELECT COUNT(*) FROM message_claims WHERE status != 'done'")[0][0]
    fields: dict[str, Any] = {
        "previous_run_id": None,
        "previous_outcome": None,
        "previous_recovered": False,
        "unknown_calls": 0,
        "recovered_unknown_calls": 0,
        "emails_unprocessed": len(emails_waiting),
        "open_claims": int(open_claims),
    }
    if not earlier:
        return fields
    last = earlier[-1]
    fields["previous_run_id"] = last.stem
    try:
        records = read_trace(last).records
    except (OSError, TraceCorruptError):
        fields["previous_outcome"] = "unreadable"
        return fields
    began = _started(records)
    if began is not None:
        fields["emails_unprocessed"] = sum(1 for mtime in emails_waiting if mtime <= began)
    final: dict[str, dict[str, Any]] = {}
    for record in records:
        if record.get("type") == "call":
            final[record["call_id"]] = record
    unknown = [r for r in final.values() if r.get("state") == "unknown"]
    fields["unknown_calls"] = len(unknown)
    fields["recovered_unknown_calls"] = sum(1 for r in unknown if r.get("recovered") is True)
    summary = next((r for r in reversed(records) if r.get("control") == "run_summary"), None)
    if summary is not None:
        fields["previous_outcome"] = summary.get("outcome")
        fields["previous_recovered"] = bool(summary.get("recovered"))
    return fields


def _started(records: list[dict[str, Any]]) -> float | None:
    """When a run started, in seconds since the epoch: its first record's time."""
    try:
        return datetime.fromisoformat(records[0]["ts"]).timestamp()
    except (IndexError, KeyError, TypeError, ValueError):
        return None


def previous_run_line(record: dict[str, Any]) -> str:
    """One plain line for the monitor and the run output."""
    run_id = record.get("previous_run_id")
    if run_id is None:
        return f"previous run: none; {record.get('emails_unprocessed', 0)} emails waiting"
    how = f"ended {record.get('previous_outcome')}"
    if record.get("previous_recovered"):
        how += " after a crash, recovered"
    return (
        f"previous run {run_id} {how}: {record.get('recovered_unknown_calls', 0)} calls "
        f"recovered as unknown ({record.get('unknown_calls', 0)} unknown in all), "
        f"{record.get('emails_unprocessed', 0)} emails left unprocessed, "
        f"{record.get('open_claims', 0)} claims open"
    )
