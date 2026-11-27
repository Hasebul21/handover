"""SIGKILL in the middle of a batch: each email is processed exactly once after a restart.

The run process is killed with SIGKILL at three points of a batch of five fund emails:
while a ledger write is in flight, after a write completed but before its reply, and
after a reply was written. A second `hr-steward run --once` recovers the dead run (T-4)
and resumes the open claim. Then, for every email: one ledger entry, one approval reply,
one claim marked done, and one `completed` request. No balance is charged twice.
"""

import os
import signal
import sqlite3
import time

import pytest

from support.rows import fund_body, fund_reply, mail
from support.workspace import (
    all_records,
    drop,
    ledger,
    make_workspace,
    outbox,
    remaining,
    run_cli,
    start_cli,
)

CONTROL_TEST = "T-4"
PEOPLE = {
    "E013": "samir.lockett@acme.example",
    "E014": "ingrid.calloway@acme.example",
    "E015": "victor.marlow@acme.example",
    "E016": "aisha.redfern@acme.example",
    "E017": "felix.gantry@acme.example",
}
MESSAGES = {f"msg-{7000 + i}": eid for i, eid in enumerate(PEOPLE, start=1)}


def calls_named(records, name):
    ids = {r["call_id"] for r in records if r.get("state") == "proposed" and r.get("name") == name}
    return [r for r in records if r.get("call_id") in ids]


POINTS = {
    # The second ledger write has started and is still waiting on the sandbox.
    "write_in_flight": lambda ws: (
        sum(
            1 for r in calls_named(all_records(ws), "append_fund_ledger") if r["state"] == "started"
        )
        >= 2
    ),
    # The second ledger write completed; its read-back and reply have not finished.
    "write_done_before_reply": lambda ws: (
        sum(
            1
            for r in calls_named(all_records(ws), "append_fund_ledger")
            if r["state"] == "completed"
        )
        >= 2
    ),
    # The second reply is in the outbox.
    "reply_written": lambda ws: len(list((ws / "mailbox" / "outbox").glob("*.json"))) >= 2,
}


def wait_for(predicate, proc, timeout=60.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if predicate():
                return True
        except (FileNotFoundError, ValueError):
            pass
        if proc.poll() is not None:
            return False
        time.sleep(0.01)
    return False


@pytest.mark.parametrize("point", sorted(POINTS))
def test_sigkill_mid_batch_then_restart_processes_each_email_exactly_once(tmp_path, point):
    stub = {m: [fund_reply(e, 100)] for m, e in MESSAGES.items()}
    ws = make_workspace(tmp_path, stub=stub, latency={"writes": 400, "fund": 150})
    for message_id, eid in MESSAGES.items():
        drop(ws, mail(int(message_id[4:]), PEOPLE[eid], fund_body(eid, "USD 100")))

    proc = start_cli(ws, "run", "--once", "--model", "stub")
    assert wait_for(lambda: POINTS[point](ws), proc), "the run ended before the kill point"
    os.kill(proc.pid, signal.SIGKILL)
    proc.wait(timeout=10)
    assert proc.returncode == -signal.SIGKILL

    again = run_cli(ws, "run", "--once", "--model", "stub", timeout=120)
    assert again.returncode == 0, again.stderr

    records = all_records(ws)
    # T-4: the killed run was recovered, not left open.
    summaries = [r for r in records if r.get("control") == "run_summary"]
    assert len(summaries) == 2
    assert sum(1 for s in summaries if s.get("recovered")) == 1

    entries = [(e, m) for e, m, _ in ledger(ws) if m in MESSAGES]
    assert sorted(m for _, m in entries) == sorted(MESSAGES)  # one entry per email
    for message_id, eid in MESSAGES.items():
        assert (eid, message_id) in entries
        assert remaining(ws, eid) == 90000  # charged once, never twice

    replies = [n for n in outbox(ws) if n["template_id"] == "TPL-04"]
    assert sorted(n["in_reply_to"] for n in replies) == sorted(MESSAGES)
    assert len(outbox(ws)) == len(MESSAGES)  # no other notice, no second reply

    completed = {}
    request_of = {}
    for r in records:
        if r.get("control") == "request_start":
            request_of[r["request_id"]] = r["message_id"]
        if r.get("control") == "request_end" and r["outcome"] == "completed":
            message_id = request_of[r["request_id"]]
            completed[message_id] = completed.get(message_id, 0) + 1
        if r.get("control") == "claim_closed" and r["outcome"] == "completed":
            # The killed run decided this request and died before it closed the claim.
            if any(
                x.get("control") == "request_end"
                and x["request_id"] == r["request_id"]
                and x["outcome"] == "completed"
                for x in records
            ):
                continue  # already counted by its own request_end
            completed[r["message_id"]] = completed.get(r["message_id"], 0) + 1
    assert completed == {m: 1 for m in MESSAGES}

    conn = sqlite3.connect(ws / "data" / "agent_state.db")
    try:
        claims = dict(conn.execute("SELECT message_id, status FROM message_claims").fetchall())
    finally:
        conn.close()
    assert claims == {m: "done" for m in MESSAGES}
