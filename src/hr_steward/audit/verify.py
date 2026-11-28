"""`hr-steward trace verify RUN_ID`: recompute a run's hash chain and check its anchors.

It walks the records in order. Each must have the next `seq`, a `prev_hash` equal to the
hash of the record before it, and a `hash` equal to the SHA-256 of its own canonical JSON.
Then the last hash and the record count must match the anchors: traces/<run_id>.head and,
when a state database is given, its `trace_heads` row. A torn last line, which a crash can
leave, is ignored. The first problem found is reported with its `seq`.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from hr_steward.runtime.anchor import Head, read_head
from hr_steward.runtime.trace import genesis_hash, record_hash


@dataclass(frozen=True)
class Verdict:
    ok: bool
    records: int
    head_hash: str | None
    broken_seq: int | None = None
    reason: str | None = None
    torn_bytes: int = 0
    anchors: tuple[str, ...] = ()


def verify_trace(path: Path, run_id: str, *, db_head: Head | None = None) -> Verdict:
    data = path.read_bytes()
    end = data.rfind(b"\n") + 1
    torn = len(data) - end
    lines = data[:end].split(b"\n")[:-1]
    previous = genesis_hash(run_id)
    expected = 1
    last: dict | None = None

    def broken(seq: int, reason: str) -> Verdict:
        return Verdict(False, expected - 1, previous, seq, reason, torn)

    for raw in lines:
        try:
            record = json.loads(raw)
        except ValueError:
            return broken(expected, "the line is not valid JSON")
        if not isinstance(record, dict):
            return broken(expected, "the line is not a JSON object")
        seq = record.get("seq")
        if seq != expected:
            return broken(expected, f"seq {expected} is missing or out of order (found seq {seq})")
        if record.get("run_id") != run_id:
            return broken(expected, "the record belongs to another run")
        if "hash" not in record or "prev_hash" not in record:
            return broken(expected, "the record has no hash")
        if record["prev_hash"] != previous:
            return broken(expected, f"prev_hash does not match the hash of seq {expected - 1}")
        if record_hash(record) != record["hash"]:
            return broken(expected, "the hash does not match the record's content")
        if record.get("control") == "run_summary" and record.get("head_hash") != previous:
            return broken(expected, "the run summary's head_hash does not match the chain")
        previous = record["hash"]
        expected += 1
        last = record
    count = expected - 1

    finished = last is not None and last.get("control") == "run_summary"
    anchors: list[tuple[str, Head]] = []
    file_head = read_head(path)
    if file_head is not None:
        anchors.append((path.with_suffix(".head").name, file_head))
    elif finished:
        return Verdict(False, count, previous, count, "the run ended but has no .head anchor", torn)
    if db_head is not None:
        anchors.append(("the agent database", db_head))
    for name, head in anchors:
        if head.run_id != run_id:
            return Verdict(False, count, previous, count, f"{name} belongs to another run", torn)
        if count > head.records:
            return Verdict(
                False,
                count,
                previous,
                head.records + 1,
                f"a record follows the head anchored in {name} (seq {head.records})",
                torn,
            )
        if count < head.records:
            return Verdict(
                False,
                count,
                previous,
                count + 1,
                f"records are missing: {name} anchors seq {head.records}",
                torn,
            )
        if previous != head.head_hash:
            return Verdict(
                False, count, previous, count, f"the head hash does not match {name}", torn
            )
    return Verdict(True, count, previous, None, None, torn, tuple(name for name, _ in anchors))


def verify_command(
    traces: Path,
    run_id: str,
    *,
    db_head: Callable[[str], Head | None] | None = None,
    out: Callable[[str], None] = print,
) -> int:
    path = Path(traces) / f"{run_id}.jsonl"
    if not path.exists():
        out(f"no trace for {run_id} in {traces}")
        return 2
    verdict = verify_trace(path, run_id, db_head=db_head(run_id) if db_head else None)
    torn = f", ignored a torn last line of {verdict.torn_bytes} bytes" if verdict.torn_bytes else ""
    if verdict.ok:
        where = ", ".join(verdict.anchors) if verdict.anchors else "no anchor yet"
        out(
            f"OK {run_id}: {verdict.records} records, head {verdict.head_hash}, "
            f"anchors: {where}{torn}"
        )
        return 0
    out(f"BROKEN {run_id} at seq {verdict.broken_seq}: {verdict.reason}{torn}")
    return 1
