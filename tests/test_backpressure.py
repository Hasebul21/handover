"""Backpressure: a full queue stops intake, and a request that waits too long expires.

BUDGET-12: one batch takes in at most `budgets.max_queue_depth` items. With the depth set
to 2 and the fund endpoints slow, so one call is held open while the rest wait, the third
email stays unmarked in the inbox and a chat message gets the TPL-14 busy reply once. The
next run takes both in: nothing is dropped, and the busy reply is not sent twice.

BUDGET-13: a request still waiting `budgets.queue_expiry_minutes` after it was taken in
ends `failed` with cause `queue_expired`, a case for HR and the status label Failed. The
loop's clock is moved past the expiry while the first request holds a slow call open.
"""

import asyncio
import json
import re
import time
from pathlib import Path

import yaml
from test_stop_under_load import mixed_queue, trace_of

from hr_steward.agent.loop import LoopConfig, run_loop
from hr_steward.evals.runner import load_rows
from hr_steward.sandbox.settings import load_settings
from hr_steward.state import AgentState

from support.served import served_sandbox
from support.workspace import all_records, make_workspace, outbox, run_cli

CONTROL_TEST = "Backpressure, BUDGET-12 and BUDGET-13"
REPO = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}


def set_budget(ws: Path, name: str, value: int) -> None:
    path = ws / "rules" / "rules.yaml"
    text, count = re.subn(rf"(\n  {name}: )\d+", rf"\g<1>{value}", path.read_text())
    assert count == 1
    path.write_text(text)


def set_slow_ms(ws: Path, ms: int) -> None:
    path = ws / "config" / "sandbox.yaml"
    settings = yaml.safe_load(path.read_text())
    settings["slow_ms"] = ms
    path.write_text(yaml.safe_dump(settings))


def drop_chat(ws: Path, row_id: str) -> tuple[str, dict]:
    row = ROWS[row_id]
    (item,) = row["chat"]
    item = dict(item)
    folder = ws / "mailbox" / "chat"
    folder.mkdir(parents=True, exist_ok=True)
    name = item.pop("file")
    (folder / name).write_text(json.dumps(item))
    return name, row["stub"]


def handled_files(ws: Path) -> dict[str, str]:
    state = AgentState.create(ws / "data" / "agent_state.db")
    try:
        return dict(state.query("SELECT file_name, disposition FROM inbox_files"))
    finally:
        state.close()


def test_a_full_queue_leaves_mail_unmarked_and_tells_a_chat_user_once(tmp_path, results_dir):
    ws = make_workspace(tmp_path, faults={"fund": "slow"})
    set_slow_ms(ws, 600)
    set_budget(ws, "max_queue_depth", 2)
    stub = mixed_queue(ws)
    chat_name, chat_stub = drop_chat(ws, "S-ROUTE-07")
    stub.update(chat_stub)
    # A chat file from someone who is not a listed HR user gets no busy reply (ID-04).
    stranger = {
        "session_id": "chat-20261201-77",
        "hr_user": "E005",
        "timestamp": "2026-12-01T15:05:00+06:00",
        "text": "Please approve my fund request.",
    }
    (ws / "mailbox" / "chat" / "20261201T090500Z-0002.json").write_text(json.dumps(stranger))
    (ws / "tests" / "fixtures" / "stub" / "book.yaml").write_text(yaml.safe_dump({"stub": stub}))
    mails = sorted(p.name for p in (ws / "mailbox" / "inbox").iterdir())
    assert len(mails) == 3

    with served_sandbox(ws) as base:
        first = run_cli(ws, "run", "--once", "--model", "stub", "--sandbox-url", base)
        assert first.returncode == 0, first.stdout + first.stderr
        (run_1,) = sorted(p.stem for p in (ws / "traces").glob("run-*.jsonl"))
        recs = trace_of(ws, run_1)
        (pressure,) = [r for r in recs if r.get("control") == "backpressure"]
        assert pressure["taken"] == 2 and pressure["max_queue_depth"] == 2
        assert pressure["mail_left_in_inbox"] == 1 and pressure["chat_waiting"] == 2
        assert pressure["rule_ids"] == ["BUDGET-12"]
        # The third email is still in the inbox, unmarked; the two taken in are marked.
        handled = handled_files(ws)
        assert sorted(handled) == mails[:2]
        assert (ws / "mailbox" / "inbox" / mails[2]).exists()
        assert f"chat/{chat_name}" not in handled
        busy = [m for m in outbox(ws) if m.get("template_id") == "TPL-14"]
        assert len(busy) == 1, busy
        assert "is waiting and nothing has been done yet" in busy[0]["body"]
        busy_end = next(
            r for r in recs if r.get("control") == "request_end" and r.get("cause") == "queue_full"
        )
        assert busy_end["outcome"] == "cancelled" and busy_end["rule_ids"] == ["BUDGET-12"]
        assert busy_end["reply_sent"] is True

        second = run_cli(ws, "run", "--once", "--model", "stub", "--sandbox-url", base)
        assert second.returncode == 0, second.stdout + second.stderr

    handled = handled_files(ws)
    assert sorted(f for f in handled if not f.startswith("chat/")) == mails
    assert f"chat/{chat_name}" in handled
    assert len([m for m in outbox(ws) if m.get("template_id") == "TPL-14"]) == 1
    starts = [r for r in all_records(ws) if r.get("control") == "request_start"]
    assert sum(1 for r in starts if r.get("busy")) == 1
    # The second run takes the last email and the HR user's chat in. Only the stranger's
    # chat is left over, and it gets no busy reply.
    (later,) = [r for r in all_records(ws)[len(recs) :] if r.get("control") == "backpressure"]
    assert later["mail_left_in_inbox"] == 0 and later["chat_waiting"] == 1

    if results_dir is not None:
        out = results_dir / "backpressure"
        out.mkdir(parents=True, exist_ok=True)
        for path in sorted((ws / "traces").glob("run-*.jsonl")):
            (out / path.name).write_text(path.read_text())
        (out / "queue-full.json").write_text(
            json.dumps(
                {
                    "max_queue_depth": 2,
                    "inbox": mails,
                    "chat": chat_name,
                    "backpressure_record": pressure,
                    "busy_reply": busy[0]["body"],
                    "handled_after_two_runs": handled,
                },
                indent=2,
            )
            + "\n"
        )


def test_a_request_waiting_past_the_expiry_ends_failed_with_a_case(tmp_path, results_dir):
    ws = make_workspace(tmp_path, faults={"fund": "slow"})
    set_slow_ms(ws, 800)
    stub = mixed_queue(ws)
    (ws / "tests" / "fixtures" / "stub" / "book.yaml").write_text(yaml.safe_dump({"stub": stub}))
    offset = [0.0]
    cfg = LoopConfig(
        root=ws,
        env_file=None,
        sandbox_settings=load_settings(ws / "config" / "sandbox.yaml"),
        model="stub",
        install_signals=False,
        clock=lambda: time.monotonic() + offset[0],
    )

    async def main():
        task = asyncio.create_task(run_loop(cfg))
        end = time.monotonic() + 30
        while time.monotonic() < end:
            traces = sorted((ws / "traces").glob("run-*.jsonl"))
            if traces:
                recs = trace_of(ws, traces[-1].stem)
                names = {r["call_id"]: r.get("name") for r in recs if r.get("state") == "proposed"}
                if any(
                    r.get("state") == "started" and names.get(r["call_id"]) == "get_fund_balance"
                    for r in recs
                ):
                    break
            await asyncio.sleep(0.02)
        # The first request holds a slow call open; the clock moves past the expiry.
        offset[0] = 31 * 60
        return await task

    report = asyncio.run(main())
    (run_id,) = report.run_ids
    recs = trace_of(ws, run_id)
    ends = [r for r in recs if r.get("control") == "request_end"]
    assert len(ends) == 3
    first, *expired = ends
    assert first["outcome"] == "completed"
    assert len(expired) == 2
    for end in expired:
        assert end["outcome"] == "failed" and end["cause"] == "queue_expired"
        assert end["rule_ids"] == ["BUDGET-13"] and end["waited_s"] >= 30 * 60
        case = end["case_file"]
        assert case, end
        assert (ws / case).exists() or (ws / "outputs" / "cases" / case).exists(), case
        assert end["calls"] >= 2  # the case write and its read-back, no model call
        models = [
            r for r in recs if r.get("request_id") == end["request_id"] and r.get("kind") == "model"
        ]
        assert models == []
    state = AgentState.create(ws / "data" / "agent_state.db")
    try:
        labels = dict(
            state.query(
                "SELECT request_id, label FROM request_status_events WHERE request_id IN (?, ?) "
                "ORDER BY seq",
                expired[0]["request_id"],
                expired[1]["request_id"],
            )
        )
    finally:
        state.close()
    assert set(labels.values()) == {"Failed"}
    # Both expired emails are closed: a later run does not take them in again.
    again = run_cli(ws, "run", "--once", "--model", "stub")
    assert again.returncode == 0, again.stderr
    assert "requests handled: 0" in again.stdout

    if results_dir is not None:
        out = results_dir / "backpressure"
        out.mkdir(parents=True, exist_ok=True)
        (out / f"expiry-{run_id}.jsonl").write_text((ws / "traces" / f"{run_id}.jsonl").read_text())
        (out / "queue-expired.json").write_text(
            json.dumps({"queue_expiry_minutes": 30, "expired": expired}, indent=2) + "\n"
        )
