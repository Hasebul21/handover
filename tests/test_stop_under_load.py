"""Stop under load: a mixed queue of two fund requests and a leave request, three times in a row.

The sandbox runs as its own process with its fund endpoints slow, so the first fund
request's balance read is active while its write and read-back wait in the queue. Then
`hr-steward stop RUN_ID` stops the run. Each time, the active read must end `cancelled`,
at least one queued call must end `cancelled` without being dispatched, and the three
messages must stay for the next run. A last run with no fault then handles each message
exactly once. The stop latency is printed and saved. A latency over 2 seconds is recorded,
not hidden, and does not fail the test: the target is measured, not promised.
"""

import json
import time
from pathlib import Path

import yaml

from hr_steward.evals.runner import load_rows

from support.rows import MAIL, fund_body, fund_reply, mail
from support.served import served_sandbox
from support.workspace import all_records, drop, ledger, make_workspace, run_cli, start_cli

CONTROL_TEST = "T-8, T-9, T-10 under load"
REPO = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
RUNS = 3
TARGET_MS = 2000


def mixed_queue(ws: Path) -> dict[str, list]:
    """Two fund requests and one leave request. Returns the stub book."""
    stub: dict[str, list] = {}
    second = mail(1101, MAIL["E005"], fund_body("E005", "USD 40"))
    drop(ws, second)
    stub["msg-1101"] = [fund_reply("E005", 40)]
    for row_id in ("S-FUND-01", "S-LEAVE-01"):
        row = ROWS[row_id]
        for item in row["inbox"]:
            drop(ws, item)
        stub.update(row["stub"])
    return stub


def wait_for(predicate, timeout=30.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = predicate()
        if value:
            return value
        time.sleep(0.02)
    return None


def trace_of(ws: Path, run_id: str) -> list[dict]:
    path = ws / "traces" / f"{run_id}.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines() if line.endswith("}")]


def states_now(recs: list[dict]) -> dict[str, str]:
    states: dict[str, str] = {}
    for r in recs:
        if r.get("type") == "call":
            states[r["call_id"]] = r["state"]
    return states


def read_active_with_queue(ws: Path, known: set[str]):
    """The new run's ID once a fund read is active and at least one call waits behind it."""
    for path in sorted((ws / "traces").glob("run-*.jsonl")):
        if path.stem in known:
            continue
        recs = trace_of(ws, path.stem)
        names = {r["call_id"]: r.get("name") for r in recs if r.get("state") == "proposed"}
        now = states_now(recs)
        active = [c for c, s in now.items() if s == "started" and names[c] == "get_fund_balance"]
        queued = [c for c, s in now.items() if s == "queued"]
        if active and queued:
            return path.stem
    return None


def check_stopped_run(recs: list[dict]) -> dict:
    """The pass condition of one stop under load. Returns what it found."""
    stop = next(r for r in recs if r.get("control") == "stop_requested")
    assert stop["source"] == "command"
    calls: dict[str, list[dict]] = {}
    for r in recs:
        if r.get("type") == "call":
            calls.setdefault(r["call_id"], []).append(r)
    active = stop["active_call_ids"]
    queued = stop["queued_call_ids"]
    assert len(active) == 1, active
    read = calls[active[0]]
    assert read[0]["name"] == "get_fund_balance" and read[0]["effect"] == "read"
    assert [r["state"] for r in read][-2:] == ["cancel_requested", "cancelled"]
    assert queued, "nothing was queued at the stop"
    for call_id in queued:
        history = [r["state"] for r in calls[call_id]]
        assert "started" not in history and history[-1] == "cancelled"
        assert calls[call_id][-1]["stop"] is True
    stop_seq = stop["seq"]
    late = [r["call_id"] for r in recs if r.get("state") == "started" and r["seq"] > stop_seq]
    assert late == []
    ack = next(r for r in recs if r.get("control") == "stop_acknowledged")
    assert ack["unconfirmed"] == []
    ends = [r for r in recs if r.get("control") == "request_end"]
    assert [e["outcome"] for e in ends] == ["cancelled"]
    assert ends[0]["rule_ids"] == ["STOP-01"]
    summary = recs[-1]
    assert summary["control"] == "run_summary" and summary["outcome"] == "stopped"
    assert summary["stop_latency_ms"] == ack["latency_ms"]
    return {
        "active_cancelled": active,
        "queued_cancelled": queued,
        "latency_ms": ack["latency_ms"],
        "latency_target_met": ack["latency_ms"] < TARGET_MS,
    }


def set_fault(ws: Path, fault: str) -> None:
    path = ws / "config" / "sandbox.yaml"
    settings = yaml.safe_load(path.read_text())
    settings["groups"]["fund"]["fault"] = fault
    path.write_text(yaml.safe_dump(settings))


def test_a_stop_under_load_cancels_the_active_read_and_the_queue_three_times(tmp_path, results_dir):
    ws = make_workspace(tmp_path, faults={"fund": "slow"})
    stub = mixed_queue(ws)
    (ws / "tests" / "fixtures" / "stub" / "book.yaml").write_text(yaml.safe_dump({"stub": stub}))
    inbox = sorted(p.name for p in (ws / "mailbox" / "inbox").iterdir())
    assert len(inbox) == 3

    seeded = ledger(ws)
    found: list[dict] = []
    known: set[str] = set()
    with served_sandbox(ws) as base:
        for number in range(1, RUNS + 1):
            proc = start_cli(ws, "run", "--once", "--model", "stub", "--sandbox-url", base)
            run_id = wait_for(lambda: read_active_with_queue(ws, known))
            assert run_id, f"run {number}: no read became active with a queue behind it"
            known.add(run_id)
            stopped = run_cli(ws, "stop", run_id)
            out, err = proc.communicate(timeout=30)
            assert stopped.returncode == 0, stopped.stdout + stopped.stderr
            assert proc.returncode == 0, err
            print(f"run {number} {run_id}: {stopped.stdout.strip()}")
            recs = trace_of(ws, run_id)
            result = {"run": number, "run_id": run_id, **check_stopped_run(recs)}
            result["stop_output"] = stopped.stdout.strip().splitlines()
            # The independent transport counter agrees with the dispatcher.
            assert recs[-1]["reconciled"] is True, recs[-1].get("transport")
            result["transport"] = recs[-1]["transport"]
            # `trace show` and the replay work on the stopped run.
            shown = run_cli(ws, "trace", "show", run_id)
            assert shown.returncode == 0, shown.stdout + shown.stderr
            assert run_id in shown.stdout
            replayed = run_cli(ws, "replay", run_id)
            assert replayed.returncode == 0, replayed.stdout + replayed.stderr
            lines = replayed.stdout.strip().splitlines()
            assert lines and all(line.startswith("REPLAY, not live:") for line in lines)
            assert " 0 differ" in lines[-1] and "0 adapter calls" in lines[-1]
            result["replay_summary"] = lines[-1]
            found.append(result)
            # Nothing was written, and every message waits for the next run.
            assert ledger(ws) == seeded
            if results_dir is not None:
                out_dir = results_dir / "stop-under-load" / f"run-{number}"
                out_dir.mkdir(parents=True, exist_ok=True)
                (out_dir / "stop.txt").write_text(stopped.stdout)
                (out_dir / "trace-show.txt").write_text(shown.stdout)
                (out_dir / "replay.txt").write_text(replayed.stdout)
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
    messages = sorted(m for _, m, _ in ledger(ws)[len(seeded) :])
    assert messages and len(messages) == len(set(messages))  # no effect is doubled

    if results_dir is not None:
        (results_dir / "stop-under-load.json").write_text(
            json.dumps(
                {
                    "model": "scripted stub model, not live decisions",
                    "sandbox": "hr-steward sandbox serve, fund endpoints slow (5000 ms)",
                    "inbox": inbox,
                    "target_ms": TARGET_MS,
                    "runs": found,
                    "final_run_outcomes": sorted(e["outcome"] for e in done),
                },
                indent=2,
            )
            + "\n"
        )
    for result in found:
        print(f"stop latency run {result['run']}: {result['latency_ms']} ms")
