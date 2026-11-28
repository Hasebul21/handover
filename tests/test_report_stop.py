"""A stop cancels an active report read, with the slow sandbox endpoint, three times in a row.

The sandbox runs as its own process with its attendance endpoints slow, so a report's
attendance read is in flight while the next reads wait in the plan queue. The report
starts by itself: the loop last saw November and the sandbox date is 1 December. Then
`hr-steward stop RUN_ID` stops the run. Each time the active read must end `cancelled`, the
queued reads must end `cancelled` without starting, the request ends `cancelled`, the
`reports` row says `cancelled`, no report file exists, and the month is not marked as seen,
so the next run resumes. A last run with no fault finishes the same request exactly once:
one report, one notice. A latency over 2 seconds is recorded, not hidden.
"""

import json
import sqlite3
from pathlib import Path

import yaml
from test_stop_under_load import TARGET_MS, states_now, trace_of, wait_for

from hr_steward.agent.report_store import ReportStore
from hr_steward.state import AgentState

from support.served import served_sandbox
from support.workspace import all_records, make_workspace, outbox, run_cli, start_cli

CONTROL_TEST = "T-8, T-9, T-10 on the monthly report"
RUNS = 3


def read_active_with_queue(ws: Path, known: set[str]):
    for path in sorted((ws / "traces").glob("run-*.jsonl")):
        if path.stem in known:
            continue
        recs = trace_of(ws, path.stem)
        names = {r["call_id"]: r.get("name") for r in recs if r.get("state") == "proposed"}
        now = states_now(recs)
        active = [c for c, s in now.items() if s == "started" and names[c] == "read_attendance"]
        queued = [c for c, s in now.items() if s == "queued" and names[c] == "read_attendance"]
        if active and queued:
            return path.stem
    return None


def set_fault(ws: Path, fault: str) -> None:
    path = ws / "config" / "sandbox.yaml"
    settings = yaml.safe_load(path.read_text())
    settings["groups"]["attendance"]["fault"] = fault
    path.write_text(yaml.safe_dump(settings))


def reports(ws: Path):
    conn = sqlite3.connect(ws / "data" / "agent_state.db")
    try:
        return conn.execute(
            "SELECT month, status, trigger, request_id FROM reports ORDER BY report_id"
        ).fetchall()
    finally:
        conn.close()


def check_stopped(recs: list[dict]) -> dict:
    stop = next(r for r in recs if r.get("control") == "stop_requested")
    assert stop["source"] == "command"
    calls: dict[str, list[dict]] = {}
    for r in recs:
        if r.get("type") == "call":
            calls.setdefault(r["call_id"], []).append(r)
    active, queued = stop["active_call_ids"], stop["queued_call_ids"]
    assert len(active) == 1, active
    read = calls[active[0]]
    assert read[0]["name"] == "read_attendance" and read[0]["effect"] == "read"
    assert [r["state"] for r in read][-2:] == ["cancel_requested", "cancelled"]
    assert queued, "no read waited in the queue at the stop"
    for call_id in queued:
        history = [r["state"] for r in calls[call_id]]
        assert "started" not in history and history[-1] == "cancelled"
    late = [r["call_id"] for r in recs if r.get("state") == "started" and r["seq"] > stop["seq"]]
    assert late == []
    names = {c: h[0].get("name") for c, h in calls.items()}
    assert "generate_report" not in names.values()
    ends = [r for r in recs if r.get("control") == "request_end"]
    assert [(e["outcome"], e["rule_ids"]) for e in ends] == [("cancelled", ["STOP-01"])]
    ack = next(r for r in recs if r.get("control") == "stop_acknowledged")
    progress = [r for r in recs if r.get("control") == "report_progress"]
    return {
        "active_cancelled": active,
        "queued_cancelled": queued,
        "reads_done_before_stop": progress[-1]["reads_done"] if progress else 0,
        "latency_ms": ack["latency_ms"],
        "latency_target_met": ack["latency_ms"] < TARGET_MS,
    }


def test_a_stop_cancels_the_active_report_read_and_the_resumed_run_finishes_once(
    tmp_path, results_dir
):
    ws = make_workspace(tmp_path, latency={"attendance": 300}, faults={"attendance": "slow"})
    with AgentState.create(ws / "data" / "agent_state.db") as state:
        ReportStore(state).see_month("2026-11")  # the loop last saw November
    found: list[dict] = []
    known: set[str] = set()
    with served_sandbox(ws) as base:
        for number in range(1, RUNS + 1):
            proc = start_cli(ws, "run", "--once", "--model", "stub", "--sandbox-url", base)
            run_id = wait_for(lambda: read_active_with_queue(ws, known))
            assert run_id, f"run {number}: no report read became active with a queue behind it"
            known.add(run_id)
            stopped = run_cli(ws, "stop", run_id)
            _, err = proc.communicate(timeout=60)
            assert stopped.returncode == 0, stopped.stdout + stopped.stderr
            assert proc.returncode == 0, err
            recs = trace_of(ws, run_id)
            result = {"run": number, "run_id": run_id, **check_stopped(recs)}
            result["stop_output"] = stopped.stdout.strip().splitlines()
            found.append(result)
            assert reports(ws)[-1][1] == "cancelled"
            assert list((ws / "outputs" / "reports").glob("*")) == []  # no file written
            with AgentState.create(ws / "data" / "agent_state.db") as state:
                assert ReportStore(state).month_seen() == "2026-11"
            if results_dir is not None:
                out_dir = results_dir / "report-stop" / f"run-{number}"
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "stop.txt").write_text(stopped.stdout)
                (out_dir / f"{run_id}.jsonl").write_text(
                    (ws / "traces" / f"{run_id}.jsonl").read_text()
                )

    set_fault(ws, "none")
    with served_sandbox(ws) as base:
        final = run_cli(ws, "run", "--once", "--model", "stub", "--sandbox-url", base)
    assert final.returncode == 0, final.stderr
    rows = reports(ws)
    assert [r[1] for r in rows] == ["cancelled"] * RUNS + ["ready"]
    assert len({r[3] for r in rows}) == 1  # one request, resumed each time
    assert len(list((ws / "outputs" / "reports").glob("*.md"))) == 1
    assert [n["template_id"] for n in outbox(ws)] == ["TPL-15"]
    ends = [r for r in all_records(ws) if r.get("control") == "request_end"]
    assert [e["outcome"] for e in ends] == ["cancelled"] * RUNS + ["completed"]
    starts = [r for r in all_records(ws) if r.get("control") == "request_start"]
    assert [s["claim"] for s in starts] == ["new"] + ["resume"] * RUNS

    if results_dir is not None:
        (results_dir / "report-stop.json").write_text(
            json.dumps(
                {
                    "model": "scripted stub model; the report makes no model call",
                    "sandbox": "hr-steward sandbox serve, attendance endpoints slow (5300 ms)",
                    "trigger": "auto: the loop last saw 2026-11 and the sandbox date is 2026-12-01",
                    "target_ms": TARGET_MS,
                    "runs": found,
                    "final": {
                        "reports": [list(r) for r in rows],
                        "outcomes": [e["outcome"] for e in ends],
                    },
                },
                indent=2,
            )
        )
