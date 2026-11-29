"""The trace: one JSON line per record in traces/<run_id>.jsonl, append-only.

One writer and one lock assign `seq` and append. Each record is one `os.write` with no
Python buffer, so it is flushed on write and survives a killed process. `fsync` runs only
when the caller asks for it. A failed write breaks the writer, so nothing after it can be
appended out of order. The reader ignores a torn last line, which a crash can leave.

Every record carries `prev_hash` and `hash`: the SHA-256 of the record's canonical JSON
without its own `hash`, chained to the hash of the record before it. The first record
chains from a value derived from the run ID. The writer computes both under its lock, so
the chain follows `seq` exactly. `handover trace verify` recomputes it.
"""

import hashlib
import json
import os
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from handover import clock
from handover.runtime.rule_hits import fired_in_record

HEAD_FIELDS = ("run_id", "seq", "type", "ts")
CHAIN_FIELDS = ("prev_hash", "hash")
GENESIS_PREFIX = "hr-steward-trace:"


def genesis_hash(run_id: str) -> str:
    """The value the first record of a run chains from."""
    return hashlib.sha256(f"{GENESIS_PREFIX}{run_id}".encode()).hexdigest()


def canonical_bytes(record: dict[str, Any]) -> bytes:
    """The record without its own hash, as sorted, compact, ASCII JSON."""
    body = {k: v for k, v in record.items() if k != "hash"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


def record_hash(record: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_bytes(record)).hexdigest()


class TraceWriteError(RuntimeError):
    """A record could not be written. The run must stop."""


class TraceCorruptError(ValueError):
    """A complete line in a trace is not a JSON object."""


def utc_now() -> datetime:
    return clock.utc_now()


def format_ts(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def encode_record(record: dict[str, Any]) -> bytes:
    return (json.dumps(record, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")


def fsync_dir(directory: Path) -> None:
    """Make a new file's directory entry durable. Not every platform can open a directory."""
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


class TraceWriter:
    """The only writer of one run's trace file."""

    def __init__(
        self,
        path: Path,
        run_id: str,
        *,
        next_seq: int,
        create: bool,
        prev_hash: str | None = None,
    ) -> None:
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT
        if create:
            flags |= os.O_EXCL
        self.path = path
        self.run_id = run_id
        self.lock = threading.RLock()
        self.broken = False
        self._next_seq = next_seq
        self._fired: dict[str, set[str]] = {}
        self._prev_hash = prev_hash or genesis_hash(run_id)
        self._fd: int | None = os.open(path, flags, 0o644)
        if create:
            fsync_dir(path.parent)

    @classmethod
    def create(cls, path: Path, run_id: str) -> "TraceWriter":
        """Start a new trace. Fails if the file already exists."""
        return cls(path, run_id, next_seq=1, create=True)

    @classmethod
    def reopen(
        cls, path: Path, run_id: str, next_seq: int, prev_hash: str | None = None
    ) -> "TraceWriter":
        """Continue an existing trace, for recovery. `prev_hash` is the hash of its last
        complete record, so the chain goes on from there."""
        return cls(path, run_id, next_seq=next_seq, create=False, prev_hash=prev_hash)

    @property
    def next_seq(self) -> int:
        return self._next_seq

    @property
    def head_hash(self) -> str:
        """The hash of the last record written, or the genesis value before the first."""
        with self.lock:
            return self._prev_hash

    def fired_rules(self, request_id: str) -> set[str]:
        """The rules the records written so far show as fired for one request."""
        with self.lock:
            return set(self._fired.get(request_id, ()))

    def append(self, record: dict[str, Any], *, fsync: bool = False) -> dict[str, Any]:
        """Write one record and return it as written. Fields set to None are left out."""
        if "type" not in record:
            raise ValueError("a trace record needs a type")
        with self.lock:
            if self.broken or self._fd is None:
                raise TraceWriteError("the trace writer is closed or broken")
            line = {
                "run_id": self.run_id,
                "seq": self._next_seq,
                "type": record["type"],
                "ts": format_ts(utc_now()),
            }
            for key, value in record.items():
                if key not in HEAD_FIELDS and key not in CHAIN_FIELDS and value is not None:
                    line[key] = value
            line["prev_hash"] = self._prev_hash
            line["hash"] = record_hash(line)
            data = encode_record(line)
            try:
                self._write_all(data)
            except OSError as exc:
                self.broken = True
                raise TraceWriteError(f"trace write failed at seq {line['seq']}") from exc
            self._next_seq += 1
            self._prev_hash = line["hash"]
            request_id = line.get("request_id")
            if isinstance(request_id, str):
                self._fired.setdefault(request_id, set()).update(fired_in_record(line))
            if fsync:
                try:
                    self._fsync()
                except OSError as exc:
                    self.broken = True
                    raise TraceWriteError(f"trace fsync failed at seq {line['seq']}") from exc
            return line

    def close(self) -> None:
        with self.lock:
            if self._fd is not None:
                os.close(self._fd)
                self._fd = None

    def _write_all(self, data: bytes) -> None:
        assert self._fd is not None
        view = memoryview(data)
        while view:
            written = os.write(self._fd, view)
            view = view[written:]

    def _fsync(self) -> None:
        assert self._fd is not None
        os.fsync(self._fd)


@dataclass(frozen=True)
class TraceContents:
    records: list[dict[str, Any]]
    valid_bytes: int
    torn_bytes: int


def read_trace(path: Path) -> TraceContents:
    """Read every complete line. A last line with no newline is torn and is ignored."""
    data = path.read_bytes()
    end = data.rfind(b"\n") + 1
    records: list[dict[str, Any]] = []
    for number, raw in enumerate(data[:end].split(b"\n")[:-1], start=1):
        try:
            record = json.loads(raw)
        except ValueError as exc:
            raise TraceCorruptError(f"{path.name}: line {number} is not valid JSON") from exc
        if not isinstance(record, dict):
            raise TraceCorruptError(f"{path.name}: line {number} is not a JSON object")
        records.append(record)
    return TraceContents(records=records, valid_bytes=end, torn_bytes=len(data) - end)
