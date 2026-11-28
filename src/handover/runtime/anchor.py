"""The head anchor of a finished run: traces/<run_id>.head.

When a run ends, its last record's hash and the record count are written here, and the
loop writes the same pair to the agent database. A later edit of the trace file, even one
that recomputes every hash after it, no longer matches the anchor.
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Head:
    run_id: str
    records: int
    head_hash: str


def head_path(trace_path: Path) -> Path:
    return trace_path.with_suffix(".head")


def write_head(trace_path: Path, run_id: str, records: int, head_hash: str) -> Path:
    """Write the anchor in one step, so a reader never sees half of it."""
    path = head_path(trace_path)
    body = json.dumps({"run_id": run_id, "records": records, "head_hash": head_hash})
    temporary = path.with_name(f".{path.name}.{os.getpid()}")
    temporary.write_text(body + "\n")
    os.replace(temporary, path)
    return path


def read_head(trace_path: Path) -> Head | None:
    """The anchor next to a trace, or None when there is none or it cannot be read."""
    path = head_path(trace_path)
    try:
        data = json.loads(path.read_text())
        return Head(str(data["run_id"]), int(data["records"]), str(data["head_hash"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
