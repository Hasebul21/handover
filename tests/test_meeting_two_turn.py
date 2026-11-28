"""The two-turn meeting: HR asks in the chat, the agent proposes slots, HR confirms in a
second turn, and exactly one booking is made. S-MEET-08 also covers a repeated confirm;
this row is the plain path the tour shows."""

import sqlite3

import yaml

from handover.evals.runner import run_row

from support.workspace import REPO

ROW = REPO / "tests" / "fixtures" / "scenarios" / "S-MEET-10.yaml"


def row():
    return yaml.safe_load(ROW.read_text(encoding="utf-8"))


def test_the_row_has_one_ask_then_one_confirm_in_the_same_session():
    chat = row()["chat"]
    assert len(chat) == 2
    ask, confirm = chat
    assert "text" in ask and "event" not in ask
    assert confirm["event"] == "approval" and confirm["decision"] == "confirm"
    assert ask["session_id"] == confirm["session_id"] and ask["hr_user"] == confirm["hr_user"]
    assert confirm["timestamp"] > ask["timestamp"]


def test_the_eval_row_passes_and_exactly_one_booking_is_made(tmp_path):
    data = row()
    result = run_row(data, REPO, model="stub", workspace=tmp_path)
    assert result.status == "pass", result.problems
    expect = data["expect"]
    assert [r["outcome"] for r in expect["requests"]] == ["completed", "completed"]
    assert expect["tool_calls"]["book_event"] == 1
    assert len(expect["meeting_events"]) == 1
    conn = sqlite3.connect(tmp_path / "data" / "agent_state.db")
    try:
        events = conn.execute("SELECT COUNT(*) FROM meeting_events").fetchone()[0]
    finally:
        conn.close()
    assert events == 1


def test_the_row_expects_the_confirm_rule_and_the_booking_notice():
    data = row()
    assert "MEET-07" in [r["rule_id"] for r in data["expect"]["requests"]]
    assert "MEET-08" in data["expect"]["rules_include"]
    assert any(n["template"] == "TPL-16" for n in data["expect"]["replies"])
