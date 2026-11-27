"""Read helpers for trace assertions."""

from pathlib import Path
from typing import Any

from hr_steward.runtime.trace import read_trace

Record = dict[str, Any]


def records(path: Path) -> list[Record]:
    return read_trace(path).records


def call_records(recs: list[Record], call_id: str) -> list[Record]:
    return [r for r in recs if r["type"] == "call" and r["call_id"] == call_id]


def states(recs: list[Record], call_id: str) -> list[str]:
    return [r["state"] for r in call_records(recs, call_id)]


def record_in_state(recs: list[Record], call_id: str, state: str) -> Record:
    found = [r for r in call_records(recs, call_id) if r["state"] == state]
    assert len(found) == 1, f"{call_id}: expected one {state} record, found {len(found)}"
    return found[0]


def controls(recs: list[Record], name: str) -> list[Record]:
    return [r for r in recs if r["type"] == "control" and r["control"] == name]
