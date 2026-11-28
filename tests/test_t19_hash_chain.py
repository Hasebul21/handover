"""T-19, the hash chain and `hr-steward trace verify`.

Every trace record carries `prev_hash` and `hash`. A finished run is anchored in
traces/<run_id>.head and in the agent database. Verification passes on an untouched run
and fails on each tampering: a changed middle record, a deleted record, two records in
swapped order and a forged record appended at the end, with or without a valid hash. Each
failure names the right `seq`. A torn last line is tolerated, and crash recovery goes on
with the chain after it cuts the torn tail off.
"""

import asyncio
import json
from pathlib import Path

import pytest

from hr_steward.audit.verify import verify_trace
from hr_steward.runtime.anchor import Head, read_head, write_head
from hr_steward.runtime.run import Runtime
from hr_steward.runtime.tools import Effect
from hr_steward.runtime.trace import genesis_hash, read_trace, record_hash
from hr_steward.state import AgentState

from support.builders import make_run, tool_call
from support.fakes import FakeTool
from support.workspace import drop, make_workspace, run_cli

CONTROL_TEST = "T-19"
REPO = Path(__file__).resolve().parents[1]


def finished_run(runtime: Runtime) -> tuple[str, Path]:
    run = make_run(runtime, tools={"get_leave_balance": (Effect.READ, FakeTool())})

    async def work() -> None:
        run.start_request("req-20261201-0001", channel="chat:hr")
        for step in (1, 2, 3):
            await run.dispatch(tool_call("get_leave_balance", step=step))
        run.end_request("req-20261201-0001", "completed")

    asyncio.run(work())
    run.finish()
    return run.run_id, run.trace_path


def lines(path: Path) -> list[bytes]:
    return path.read_bytes().splitlines(keepends=True)


def rewrite(path: Path, new_lines: list[bytes]) -> None:
    path.write_bytes(b"".join(new_lines))


def rehash(record: dict) -> bytes:
    record["hash"] = record_hash(record)
    return (json.dumps(record, separators=(",", ":")) + "\n").encode()


def test_every_record_is_chained_from_the_run_id(runtime):
    run_id, path = finished_run(runtime)
    records = read_trace(path).records
    assert records[0]["prev_hash"] == genesis_hash(run_id)
    for before, after in zip(records, records[1:], strict=False):
        assert after["prev_hash"] == before["hash"]
    for record in records:
        assert record["hash"] == record_hash(record)
    summary = records[-1]
    assert summary["control"] == "run_summary"
    assert summary["head_hash"] == records[-2]["hash"] == summary["prev_hash"]
    head = read_head(path)
    assert head == Head(run_id, summary["seq"], summary["hash"])


def test_an_untouched_run_verifies(runtime):
    run_id, path = finished_run(runtime)
    verdict = verify_trace(path, run_id)
    assert verdict.ok, verdict
    assert verdict.records == len(read_trace(path).records)
    assert verdict.head_hash == read_head(path).head_hash


def test_a_changed_middle_record_fails_at_its_seq(runtime):
    run_id, path = finished_run(runtime)
    rows = lines(path)
    middle = len(rows) // 2
    record = json.loads(rows[middle])
    record["result_summary"] = "tampered"
    rows[middle] = (json.dumps(record, separators=(",", ":")) + "\n").encode()
    rewrite(path, rows)
    verdict = verify_trace(path, run_id)
    assert not verdict.ok
    assert verdict.broken_seq == record["seq"]
    assert "hash does not match" in verdict.reason


def test_a_deleted_record_fails_at_its_seq(runtime):
    run_id, path = finished_run(runtime)
    rows = lines(path)
    gone = json.loads(rows[4])["seq"]
    del rows[4]
    rewrite(path, rows)
    verdict = verify_trace(path, run_id)
    assert not verdict.ok
    assert verdict.broken_seq == gone
    assert "missing or out of order" in verdict.reason


def test_two_swapped_records_fail_at_the_first_of_them(runtime):
    run_id, path = finished_run(runtime)
    rows = lines(path)
    first = json.loads(rows[3])["seq"]
    rows[3], rows[4] = rows[4], rows[3]
    rewrite(path, rows)
    verdict = verify_trace(path, run_id)
    assert not verdict.ok
    assert verdict.broken_seq == first


@pytest.mark.parametrize("valid_hash", [False, True])
def test_a_forged_appended_record_fails_at_its_seq(runtime, valid_hash):
    run_id, path = finished_run(runtime)
    records = read_trace(path).records
    last = records[-1]
    forged = {
        "run_id": run_id,
        "seq": last["seq"] + 1,
        "type": "control",
        "ts": last["ts"],
        "control": "request_end",
        "request_id": "req-20261201-0009",
        "outcome": "completed",
        "prev_hash": last["hash"],
        "hash": "0" * 64,
    }
    line = rehash(forged) if valid_hash else (json.dumps(forged) + "\n").encode()
    with path.open("ab") as handle:
        handle.write(line)
    verdict = verify_trace(path, run_id)
    assert not verdict.ok
    assert verdict.broken_seq == forged["seq"]


def test_a_rewritten_tail_with_a_rewritten_head_file_still_fails_on_the_database(runtime):
    """An editor who recomputes the chain and the .head file is caught by the second anchor."""
    run_id, path = finished_run(runtime)
    records = read_trace(path).records
    anchored = Head(run_id, records[-1]["seq"], records[-1]["hash"])
    last = records[-1]
    forged = {
        "run_id": run_id,
        "seq": last["seq"] + 1,
        "type": "control",
        "ts": last["ts"],
        "control": "note",
        "prev_hash": last["hash"],
    }
    line = rehash(forged)
    with path.open("ab") as handle:
        handle.write(line)
    write_head(path, run_id, forged["seq"], json.loads(line)["hash"])
    assert verify_trace(path, run_id).ok  # the file anchor alone is fooled
    verdict = verify_trace(path, run_id, db_head=anchored)
    assert not verdict.ok
    assert verdict.broken_seq == forged["seq"]


def test_a_torn_last_line_is_tolerated(runtime):
    run_id, path = finished_run(runtime)
    with path.open("ab") as handle:
        handle.write(b'{"run_id":"' + run_id.encode() + b'","seq":99,"ty')
    verdict = verify_trace(path, run_id)
    assert verdict.ok, verdict
    assert verdict.torn_bytes > 0


def test_crash_recovery_continues_the_chain_after_the_torn_tail(traces_dir):
    runtime = Runtime(traces_dir, clock_today="2026-12-01")
    run = make_run(runtime, tools={"get_leave_balance": (Effect.READ, FakeTool())})

    async def work() -> None:
        run.start_request("req-20261201-0001", channel="chat:hr")
        await run.dispatch(tool_call("get_leave_balance", step=1))
        run.dispatcher.propose(tool_call("get_leave_balance", step=2))  # left queued

    asyncio.run(work())
    run.close()  # the process dies: no run summary
    with run.trace_path.open("ab") as handle:
        handle.write(b'{"run_id":"torn')
    later = Runtime(traces_dir, clock_today="2026-12-01")
    make_run(later).finish()  # the next start recovers the crashed run and anchors it
    (recovered,) = later.recovered
    records = read_trace(run.trace_path).records
    assert records[-1]["control"] == "run_summary" and records[-1]["recovered"] is True
    assert [
        r["call_id"] for r in records if r.get("type") == "call" and r.get("recovered")
    ] == recovered.unknown_calls
    assert recovered.head_hash == records[-1]["hash"]
    verdict = verify_trace(run.trace_path, run.run_id)
    assert verdict.ok, verdict


def test_trace_verify_on_a_real_run_and_after_tampering(tmp_path, results_dir):
    from hr_steward.evals.runner import load_rows

    rows = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
    row = rows["S-FUND-01"]
    ws = make_workspace(tmp_path, stub=row["stub"])
    for item in row["inbox"]:
        drop(ws, item)
    done = run_cli(ws, "run", "--once", "--model", "stub", timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    (trace,) = sorted((ws / "traces").glob("run-*.jsonl"))
    run_id = trace.stem
    state = AgentState.create(ws / "data" / "agent_state.db")
    try:
        anchored = state.trace_head(run_id)
    finally:
        state.close()
    assert anchored is not None and anchored[1] == read_head(trace).head_hash

    clean = run_cli(ws, "trace", "verify", run_id)
    assert clean.returncode == 0, clean.stdout
    assert clean.stdout.startswith(f"OK {run_id}: ")
    assert "agent database" in clean.stdout

    original = trace.read_bytes()
    outputs = {"untouched": clean.stdout.strip()}
    cases = {
        "tamper_middle": lambda rows: _tamper(rows, len(rows) // 2),
        "delete_record": lambda rows: rows[:5] + rows[6:],
        "reorder_records": lambda rows: rows[:5] + [rows[6], rows[5]] + rows[7:],
        "forged_append": lambda rows: rows + [_forged(rows[-1])],
    }
    expected_seq = {
        "tamper_middle": json.loads(original.splitlines()[len(original.splitlines()) // 2])["seq"],
        "delete_record": 6,
        "reorder_records": 6,
        "forged_append": len(original.splitlines()) + 1,
    }
    for name, change in cases.items():
        rewrite(trace, change(original.splitlines(keepends=True)))
        broken = run_cli(ws, "trace", "verify", run_id)
        assert broken.returncode == 1, (name, broken.stdout)
        assert f"at seq {expected_seq[name]}:" in broken.stdout, (name, broken.stdout)
        outputs[name] = broken.stdout.strip()
        trace.write_bytes(original)
    assert run_cli(ws, "trace", "verify", run_id).returncode == 0

    if results_dir is not None:
        out = results_dir / "trace-verify"
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{run_id}.jsonl").write_bytes(original)
        (out / f"{run_id}.head").write_text(trace.with_suffix(".head").read_text())
        (out / "verify.json").write_text(
            json.dumps(
                {"run_id": run_id, "expected_seq": expected_seq, "outputs": outputs}, indent=2
            )
            + "\n"
        )


def _tamper(rows: list[bytes], index: int) -> list[bytes]:
    record = json.loads(rows[index])
    record["result_summary"] = "tampered"
    rows = list(rows)
    rows[index] = (json.dumps(record, separators=(",", ":")) + "\n").encode()
    return rows


def _forged(last_line: bytes) -> bytes:
    last = json.loads(last_line)
    forged = {
        "run_id": last["run_id"],
        "seq": last["seq"] + 1,
        "type": "control",
        "ts": last["ts"],
        "control": "request_end",
        "request_id": "req-20261128-0099",
        "outcome": "completed",
        "prev_hash": last["hash"],
    }
    return rehash(forged)


def test_a_record_cannot_set_its_own_chain_fields(runtime):
    run = make_run(runtime)
    written = run.writer.append(
        {"type": "control", "control": "note", "hash": "x", "prev_hash": "y"}
    )
    assert written["hash"] != "x" and written["prev_hash"] != "y"
    assert written["hash"] == record_hash(written)
    run.finish()


def test_a_run_cut_short_with_its_anchor_deleted_fails(runtime):
    """Deleting the end of a run, the summary and the .head file does not pass as live."""
    run_id, path = finished_run(runtime)
    rows = lines(path)
    rewrite(path, rows[:-3])
    path.with_suffix(".head").unlink()
    verdict = verify_trace(path, run_id, live=False)
    assert not verdict.ok
    assert "not live and has no anchor" in verdict.reason
    assert verify_trace(path, run_id, live=True).ok  # a live run has no anchor yet


def test_a_finished_run_missing_from_the_database_fails(runtime):
    from hr_steward.audit.verify import MISSING

    run_id, path = finished_run(runtime)
    verdict = verify_trace(path, run_id, db_head=MISSING)
    assert not verdict.ok
    assert "agent database has no anchor" in verdict.reason
