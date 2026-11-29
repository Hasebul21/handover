"""`handover run`: start-up refusal, one trace per run, a clean stop, and no key needed."""

import json
import signal
import time

from support.rows import MAIL, fund_body, fund_reply, mail
from support.workspace import (
    all_records,
    drop,
    ledger,
    make_workspace,
    outbox,
    run_cli,
    start_cli,
)


def fund_mail(n, eid="E011", amount="USD 50"):
    return mail(n, MAIL[eid], fund_body(eid, amount))


def test_the_stub_run_works_with_no_key_and_leaves_inbox_trace_outbox_and_ledger(tmp_path):
    ws = make_workspace(tmp_path, stub={"msg-6001": [fund_reply("E011", 50)]})
    drop(ws, fund_mail(6001))

    done = run_cli(ws, "run", "--once", "--model", "stub")

    assert done.returncode == 0, done.stderr
    assert "scripted stub model, not live" in done.stdout
    assert "requests handled: 1" in done.stdout
    traces = list((ws / "traces").glob("run-*.jsonl"))
    assert len(traces) == 1
    records = all_records(ws)
    assert records[0]["control"] == "arming" and records[0]["model_impl"] == "stub"
    assert [n["template_id"] for n in outbox(ws)] == ["TPL-04"]
    assert ("E011", "msg-6001", 5000) in ledger(ws)


def test_once_with_an_empty_inbox_still_writes_one_run_and_exits(tmp_path):
    ws = make_workspace(tmp_path)
    done = run_cli(ws, "run", "--once", "--model", "stub")
    assert done.returncode == 0, done.stderr
    assert "requests handled: 0" in done.stdout
    assert len(list((ws / "traces").glob("run-*.jsonl"))) == 1


def test_each_once_run_has_its_own_trace_and_never_repeats_a_message(tmp_path):
    ws = make_workspace(
        tmp_path, stub={"msg-6002": [fund_reply("E011", 50)], "msg-6003": [fund_reply("E013", 50)]}
    )
    drop(ws, fund_mail(6002))
    assert run_cli(ws, "run", "--once", "--model", "stub").returncode == 0
    drop(ws, fund_mail(6003, "E013"))
    assert run_cli(ws, "run", "--once", "--model", "stub").returncode == 0

    traces = sorted((ws / "traces").glob("run-*.jsonl"))
    assert len(traces) == 2
    starts = [r["message_id"] for r in all_records(ws) if r.get("control") == "request_start"]
    assert starts == ["msg-6002", "msg-6003"]


def test_a_cost_limit_above_the_rules_file_refuses_to_start(tmp_path):
    ws = make_workspace(tmp_path)
    (ws / "bad.env").write_text("RUN_COST_LIMIT_USD=50\n")
    done = run_cli(ws, "run", "--once", "--model", "stub", "--env-file", "bad.env")
    assert done.returncode == 1
    assert "refusing to start" in done.stderr
    assert not (ws / "traces").exists() or not list((ws / "traces").glob("run-*.jsonl"))


def test_a_missing_sandbox_database_refuses_to_start(tmp_path):
    ws = make_workspace(tmp_path)
    (ws / "data" / "hr_sandbox.db").unlink()
    done = run_cli(ws, "run", "--once", "--model", "stub")
    assert done.returncode == 1
    assert "handover sandbox seed" in done.stderr


def test_the_live_model_with_no_key_refuses_to_start(tmp_path):
    ws = make_workspace(tmp_path)
    done = run_cli(ws, "run", "--once", "--model", "live")
    assert done.returncode == 1
    assert "refusing to start" in done.stderr
    assert not list((ws / "traces").glob("run-*.jsonl")) if (ws / "traces").exists() else True


def _wait_for(predicate, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def _polling(tmp_path, stub, *mails):
    ws = make_workspace(tmp_path, stub=stub, latency={"writes": 800})
    for item in mails:
        drop(ws, item)
    proc = start_cli(ws, "run", "--model", "stub", "--poll-interval", "0.2")
    return ws, proc


def test_sigterm_ends_the_polling_loop_cleanly_with_a_summary(tmp_path):
    ws, proc = _polling(tmp_path, {"msg-6004": [fund_reply("E011", 50)]}, fund_mail(6004))
    assert _wait_for(lambda: any(r.get("name") == "append_fund_ledger" for r in all_records(ws)))
    proc.send_signal(signal.SIGTERM)
    out, err = proc.communicate(timeout=20)

    assert proc.returncode == 0, err
    assert "stopped" in out
    summaries = [r for r in all_records(ws) if r.get("control") == "run_summary"]
    assert summaries and all(not s.get("recovered") for s in summaries)
    assert summaries[-1]["outcome"] == "stopped"
    stop = [r for r in all_records(ws) if r.get("control") == "stop_requested"]
    assert stop[0]["source"] == "sigint"


def test_the_stop_file_ends_the_loop_cleanly_and_leaves_the_rest_for_the_next_run(tmp_path):
    # Each request has its own amount: three equal ones from one employee are duplicates
    # of each other (DEDUP-01), and this test is about the stop, not about duplicates.
    amounts = {6005: 10, 6006: 11, 6007: 12}
    stub = {f"msg-{n}": [fund_reply("E011", amount)] for n, amount in amounts.items()}
    mails = [
        mail(n, MAIL["E011"], fund_body("E011", f"USD {amount}")) for n, amount in amounts.items()
    ]
    ws, proc = _polling(tmp_path, stub, *mails)
    assert _wait_for(lambda: list((ws / "traces").glob("run-*.jsonl")))
    trace = next((ws / "traces").glob("run-*.jsonl"))
    assert _wait_for(lambda: any(r.get("name") == "append_fund_ledger" for r in all_records(ws)))
    (ws / "traces" / trace.stem / "STOP").write_text("")
    out, err = proc.communicate(timeout=30)

    assert proc.returncode == 0, err
    summary = json.loads(trace.read_text().splitlines()[-1])
    assert summary["control"] == "run_summary" and summary["outcome"] == "stopped"
    stop = [r for r in all_records(ws) if r.get("control") == "stop_requested"]
    assert stop[0]["source"] == "stop_file"
    first = [r["outcome"] for r in all_records(ws) if r.get("control") == "request_end"]
    assert len(first) < 3  # the rest wait for the next run
    assert first[-1] == "cancelled"  # the request the stop cut short

    again = run_cli(ws, "run", "--once", "--model", "stub")
    assert again.returncode == 0, again.stderr
    ids = sorted(m for _, m, _ in ledger(ws) if m in stub)
    assert ids == sorted(stub)  # each message once, across both runs
    starts = [r for r in all_records(ws) if r.get("control") == "request_start"]
    assert [s["claim"] for s in starts].count("resume") == 1
    replies = [n for n in outbox(ws) if n["template_id"] == "TPL-04"]
    assert sorted(n["in_reply_to"] for n in replies) == sorted(stub)
