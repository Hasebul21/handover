"""T-15, replay is not live, and `hr-steward trace show`.

Passes when a replay makes zero adapter calls, zero live model calls and zero network
requests, writes no trace record, and prints every line with the `REPLAY, not live:`
label. The transport counter watches the replay from below: no socket connect, no process
start and no sandbox request may happen while it runs. A tampered trace must give a
mismatch, so the comparison can fail.
"""

import hashlib
import io
import json
from contextlib import redirect_stdout
from pathlib import Path

from hr_steward.audit.replay import PREFIX, replay
from hr_steward.audit.trace_show import show
from hr_steward.evals.runner import load_rows
from hr_steward.policy.rules import load_rules
from hr_steward.runtime.transport import COUNTER, install

from support.workspace import drop, make_workspace, run_cli

CONTROL_TEST = "T-15"
REPO = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}


def saved_run(tmp_path: Path, row_ids=("S-FUND-01", "S-LEAVE-01")) -> Path:
    stub: dict = {}
    for row_id in row_ids:
        stub.update(ROWS[row_id]["stub"])
    ws = make_workspace(tmp_path, stub=stub)
    for row_id in row_ids:
        for item in ROWS[row_id]["inbox"]:
            drop(ws, item)
    done = run_cli(ws, "run", "--once", "--model", "stub", timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    (trace,) = sorted((ws / "traces").glob("run-*.jsonl"))
    return trace


def folder_digest(folder: Path) -> dict[str, str]:
    return {
        str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(folder.rglob("*"))
        if p.is_file()
    }


def test_a_replay_makes_no_call_no_request_and_writes_nothing(tmp_path):
    trace = saved_run(tmp_path)
    rules = load_rules(tmp_path / "rules" / "rules.yaml")
    before = folder_digest(trace.parent)
    install()
    ops: list[dict] = []
    COUNTER.attach(ops.append)
    try:
        printed: list[str] = []
        report = replay(trace, rules, out=printed.append)
    finally:
        COUNTER.detach()
    print("\n".join(printed))
    assert ops == [], f"the replay made {len(ops)} external operation(s)"
    assert report.adapter_calls == 0
    assert folder_digest(trace.parent) == before, "the replay changed the traces folder"
    assert printed and all(line.startswith(PREFIX) for line in printed)
    assert report.ok and report.matched > 0
    assert printed[-1].endswith("0 trace records written")


def test_a_tampered_decision_is_reported_as_a_mismatch(tmp_path):
    trace = saved_run(tmp_path)
    rules = load_rules(tmp_path / "rules" / "rules.yaml")
    lines = trace.read_text().splitlines()
    for number, line in enumerate(lines):
        record = json.loads(line)
        if record.get("type") == "call" and record.get("state") == "allowed":
            record["rule_ids"] = ["FUND-99"]
            lines[number] = json.dumps(record)
            break
    else:
        raise AssertionError("no allowed call to tamper with")
    forged = tmp_path / "forged" / trace.name
    forged.parent.mkdir()
    forged.write_text("\n".join(lines) + "\n")
    report = replay(forged, rules, out=lambda _: None)
    assert not report.ok and report.mismatched >= 1


def test_trace_show_prints_each_request_in_order_and_calls_nothing(tmp_path):
    trace = saved_run(tmp_path)
    install()
    ops: list[dict] = []
    COUNTER.attach(ops.append)
    buffer = io.StringIO()
    try:
        with redirect_stdout(buffer):
            code = show(trace)
    finally:
        COUNTER.detach()
    text = buffer.getvalue()
    print(text)
    assert code == 0 and ops == []
    requests = [json.loads(line).get("request_id") for line in trace.read_text().splitlines()]
    first_ids = list(dict.fromkeys(r for r in requests if r))
    assert len(first_ids) == 2
    positions = [text.index(request_id) for request_id in first_ids]
    assert positions == sorted(positions)
