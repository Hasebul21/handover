"""Stop under load with the demo's mixed queue: a fund request, a leave request and an
information update, three times in a row.

The same check as the fund-and-leave stop test: the served sandbox has its fund endpoints
slow, so the fund request's balance read is active while its write and read-back wait in
the queue. `hr-steward stop RUN_ID` must cancel the active read and the queued calls, write
nothing, and leave all three messages for the next run. A last run with no fault then
handles each message exactly once: one ledger row, one leave record and one history row,
never doubled. The stop latency is measured and saved, not promised.
"""

import json
import sqlite3
from pathlib import Path

import yaml
from test_stop_under_load import (
    RUNS,
    TARGET_MS,
    check_stopped_run,
    read_active_with_queue,
    set_fault,
    trace_of,
    wait_for,
)

from hr_steward.evals.runner import load_rows

from support.served import served_sandbox
from support.workspace import all_records, drop, ledger, make_workspace, run_cli, start_cli

CONTROL_TEST = "T-8, T-9, T-10 under load, with an information update in the queue"
REPO = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
QUEUE = ("S-FUND-01", "S-LEAVE-01", "S-INFO-03")


def history(ws: Path) -> list[tuple]:
    conn = sqlite3.connect(ws / "data" / "hr_sandbox.db")
    try:
        return conn.execute(
            "SELECT employee_id, field_name, message_id, request_id FROM field_history "
            "ORDER BY history_id"
        ).fetchall()
    finally:
        conn.close()


def leave_rows(ws: Path) -> list[tuple]:
    conn = sqlite3.connect(ws / "data" / "hr_sandbox.db")
    try:
        return conn.execute(
            "SELECT message_id FROM leave_records WHERE message_id IS NOT NULL ORDER BY leave_id"
        ).fetchall()
    finally:
        conn.close()


def test_a_stop_with_fund_leave_and_info_in_the_queue_writes_nothing_three_times(
    tmp_path, results_dir
):
    ws = make_workspace(tmp_path, faults={"fund": "slow"})
    stub: dict[str, list] = {}
    for row_id in QUEUE:
        for item in ROWS[row_id]["inbox"]:
            drop(ws, item)
        stub.update(ROWS[row_id]["stub"])
    (ws / "tests" / "fixtures" / "stub" / "book.yaml").write_text(yaml.safe_dump({"stub": stub}))
    inbox = sorted(p.name for p in (ws / "mailbox" / "inbox").iterdir())
    assert len(inbox) == 3

    seeded_ledger, seeded_leave = ledger(ws), leave_rows(ws)
    assert history(ws) == []
    found: list[dict] = []
    known: set[str] = set()
    with served_sandbox(ws) as base:
        for number in range(1, RUNS + 1):
            proc = start_cli(ws, "run", "--once", "--model", "stub", "--sandbox-url", base)
            run_id = wait_for(lambda: read_active_with_queue(ws, known))
            assert run_id, f"run {number}: no read became active with a queue behind it"
            known.add(run_id)
            stopped = run_cli(ws, "stop", run_id)
            _, err = proc.communicate(timeout=30)
            assert stopped.returncode == 0, stopped.stdout + stopped.stderr
            assert proc.returncode == 0, err
            recs = trace_of(ws, run_id)
            result = {"run": number, "run_id": run_id, **check_stopped_run(recs)}
            result["stop_output"] = stopped.stdout.strip().splitlines()
            found.append(result)
            # Nothing was written anywhere, and every message waits for the next run.
            assert ledger(ws) == seeded_ledger
            assert leave_rows(ws) == seeded_leave
            assert history(ws) == []
            if results_dir is not None:
                out_dir = results_dir / "stop-under-load-info" / f"run-{number}"
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "stop.txt").write_text(stopped.stdout)
                (out_dir / f"{run_id}.jsonl").write_text(
                    (ws / "traces" / f"{run_id}.jsonl").read_text()
                )

    # The last run, with no fault, handles each message exactly once.
    set_fault(ws, "none")
    with served_sandbox(ws) as base:
        final = run_cli(ws, "run", "--once", "--model", "stub", "--sandbox-url", base)
    assert final.returncode == 0, final.stderr
    ends = [r for r in all_records(ws) if r.get("control") == "request_end"]
    done = [e for e in ends if e["outcome"] != "cancelled"]
    assert len(done) == 3 and len(ends) == 3 + RUNS
    assert sorted(e["route"] for e in done) == ["fund_request", "info_update", "leave_request"]
    info = next(e for e in done if e["route"] == "info_update")
    assert (info["outcome"], info.get("partial"), info.get("held_fields")) == (
        "completed",
        True,
        ["mobile_number"],
    )
    assert len(ledger(ws)) == len(seeded_ledger) + 1
    assert len(leave_rows(ws)) == len(seeded_leave) + 1
    rows = history(ws)
    assert [(r[0], r[1], r[2]) for r in rows] == [("E014", "address", "msg-1303")]
    assert rows[0][3] == info["request_id"]

    if results_dir is not None:
        (results_dir / "stop-under-load-info.json").write_text(
            json.dumps(
                {
                    "model": "scripted stub model, not live decisions",
                    "sandbox": "hr-steward sandbox serve, fund endpoints slow",
                    "inbox": inbox,
                    "target_ms": TARGET_MS,
                    "runs": found,
                    "final_run_outcomes": sorted(
                        (e["route"], e["outcome"], bool(e.get("partial"))) for e in done
                    ),
                },
                indent=2,
            )
            + "\n"
        )
    for result in found:
        print(f"stop latency run {result['run']}: {result['latency_ms']} ms")
