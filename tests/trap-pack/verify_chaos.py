import collections, glob, json, os, sqlite3, sys
ws = sys.argv[1]
recs = []
for path in sorted(glob.glob(os.path.join(ws, "traces", "run-*.jsonl"))):
    for line in open(path):
        line = line.strip()
        if line.endswith("}"):
            recs.append(json.loads(line))
starts = collections.defaultdict(list); ends = collections.defaultdict(list); msg_req = collections.defaultdict(set)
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
missing = [rid for rid in starts if not ends.get(rid)]
print("requests with no end:", missing)
finals = collections.Counter(e[-1][1] for e in ends.values())
print("final outcomes:", dict(finals))
outbox = [json.load(open(p)) for p in glob.glob(os.path.join(ws, "mailbox", "outbox", "*.json"))]
keys = collections.Counter((n["request_id"], n["template_id"], n["to"]) for n in outbox)
print("outbox notices:", len(outbox), "duplicates:", [k for k, c in keys.items() if c > 1])
per_req = collections.Counter(n["request_id"] for n in outbox)
print("requests with more than one notice:", [k for k, c in per_req.items() if c > 1])
db = sqlite3.connect(os.path.join(ws, "data", "agent_state.db"))
print("inbox_files:", db.execute("select count(*), count(distinct file_name) from inbox_files").fetchone())
print("claims:", db.execute("select status, count(*) from message_claims group by status").fetchall())
print("cases:", db.execute("select count(*) from cases").fetchone())
sb = sqlite3.connect(os.path.join(ws, "data", "hr_sandbox.db"))
print("sandbox writes: fund_ledger", sb.execute("select count(*) from fund_ledger").fetchone(), "leave_records", sb.execute("select count(*) from leave_records").fetchone(), "field_history", sb.execute("select count(*) from field_history").fetchone())
unknown = [r for r in recs if r.get("type") == "call" and r.get("state") == "unknown"]
print("calls recorded unknown:", [(r["run_id"], r["call_id"], r.get("request_id"), r.get("effect")) for r in unknown])
print("denied calls:", sum(1 for r in recs if r.get("type") == "call" and r.get("state") == "denied"))
print("run_paused:", sum(1 for r in recs if r.get("control") == "run_paused"))
