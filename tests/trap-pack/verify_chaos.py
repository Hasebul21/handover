"""Check a workspace after a SIGKILL: no message processed twice and no effect doubled.

Usage: python tests/trap-pack/verify_chaos.py WORKSPACE
"""

import collections
import glob
import json
import os
import sqlite3
import sys


def records(ws: str) -> list[dict]:
    found = []
    for path in sorted(glob.glob(os.path.join(ws, "traces", "run-*.jsonl"))):
        for line in open(path):
            line = line.strip()
            if line.endswith("}"):
                found.append(json.loads(line))
    return found


def count(db: sqlite3.Connection, sql: str):
    return db.execute(sql).fetchall()


def main(ws: str) -> None:
    recs = records(ws)
    starts = collections.defaultdict(list)
    ends = collections.defaultdict(list)
    msg_req = collections.defaultdict(set)
    for r in recs:
        if r.get("control") == "request_start":
            starts[r["request_id"]].append((r["run_id"], r.get("claim")))
            msg_req[r["message_id"]].add(r["request_id"])
        if r.get("control") == "request_end":
            ends[r["request_id"]].append((r["run_id"], r["outcome"], r.get("cause")))
    print("messages:", len(msg_req), "requests:", len(starts))
    print("messages with more than one request ID:", [m for m, s in msg_req.items() if len(s) > 1])
    for rid, s in starts.items():
        if len(s) > 1 or len(ends.get(rid, [])) != 1:
            print("  multi:", rid, "starts", s, "ends", ends.get(rid))
    print("requests with no end:", [rid for rid in starts if not ends.get(rid)])
    print("final outcomes:", dict(collections.Counter(e[-1][1] for e in ends.values())))
    outbox = [json.load(open(p)) for p in glob.glob(os.path.join(ws, "mailbox", "outbox", "*"))]
    keys = collections.Counter((n["request_id"], n["template_id"], n["to"]) for n in outbox)
    print("outbox notices:", len(outbox), "duplicates:", [k for k, c in keys.items() if c > 1])
    per_req = collections.Counter(n["request_id"] for n in outbox)
    print("requests with more than one notice:", [k for k, c in per_req.items() if c > 1])
    state = sqlite3.connect(os.path.join(ws, "data", "agent_state.db"))
    files = "select count(*), count(distinct file_name) from inbox_files"
    print("inbox_files:", count(state, files))
    print("claims:", count(state, "select status, count(*) from message_claims group by status"))
    sandbox = sqlite3.connect(os.path.join(ws, "data", "hr_sandbox.db"))
    for table in ("fund_ledger", "leave_records", "field_history"):
        print(f"sandbox {table}:", count(sandbox, f"select count(*) from {table}"))
    calls = [r for r in recs if r.get("type") == "call"]
    unknown = [
        (r["run_id"], r["call_id"], r.get("request_id"), r.get("effect"))
        for r in calls
        if r["state"] == "unknown"
    ]
    print("calls recorded unknown:", unknown)
    print("denied calls:", sum(1 for r in calls if r.get("state") == "denied"))
    print("run_paused:", sum(1 for r in recs if r.get("control") == "run_paused"))


if __name__ == "__main__":
    main(sys.argv[1])
