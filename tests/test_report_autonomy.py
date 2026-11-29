"""The report starts by itself (decision 31): `handover run` builds the previous month's
report when the sandbox date enters a new month and that month has no report. Nobody presses
a button. The sandbox date is `clock.today` in the rules file.

The loop notes the month it saw on each poll. The first poll in a new workspace only notes
it, so a fresh clone does not start a report on its own. A month that already has a ready
report is not built again, and REPORT-06 still stops a second run from the command.
"""

import json
import sqlite3

import yaml

from support.workspace import all_records, make_workspace, outbox, run_cli


def report_notices(ws) -> list[str]:
    # The loop also sends HR the daily summary (TPL-20) when the sandbox day changes. It has
    # its own tests, so only the report's notices are counted here.
    return [n["template_id"] for n in outbox(ws) if n["template_id"] != "TPL-20"]


def set_today(ws, day: str) -> None:
    path = ws / "rules" / "rules.yaml"
    data = yaml.safe_load(path.read_text())
    data["clock"]["today"] = day
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def reports(ws):
    conn = sqlite3.connect(ws / "data" / "agent_state.db")
    try:
        return conn.execute(
            "SELECT month, status, trigger, request_id FROM reports ORDER BY report_id"
        ).fetchall()
    finally:
        conn.close()


def month_seen(ws):
    conn = sqlite3.connect(ws / "data" / "agent_state.db")
    try:
        row = conn.execute("SELECT value FROM loop_marks WHERE name = 'sandbox_month'").fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def once(ws):
    done = run_cli(ws, "run", "--once", "--model", "stub")
    assert done.returncode == 0, done.stderr
    return done


def test_the_report_starts_by_itself_when_the_sandbox_date_enters_a_new_month(tmp_path):
    ws = make_workspace(tmp_path)
    set_today(ws, "2026-11-30")
    first = once(ws)
    assert "requests handled: 0" in first.stdout
    assert month_seen(ws) == "2026-11" and reports(ws) == []

    set_today(ws, "2026-12-01")  # the sandbox date enters December
    second = once(ws)
    assert "requests handled: 1" in second.stdout
    assert [(m, s, t) for m, s, t, _ in reports(ws)] == [("2026-11", "ready", "auto")]
    assert month_seen(ws) == "2026-12"
    records = all_records(ws)
    trigger = [r for r in records if r.get("control") == "report_trigger"]
    assert trigger[0]["trigger"] == "auto"
    assert (trigger[0]["month_seen"], trigger[0]["month_now"]) == ("2026-11", "2026-12")
    assert trigger[0]["sandbox_today"] == "2026-12-01"
    start = next(r for r in records if r.get("control") == "request_start")
    assert start["channel"] == "schedule:report" and start["route_decided_by"] == "code"
    assert start.get("submitted_by") is None
    assert report_notices(ws) == ["TPL-15"]
    assert not [r for r in records if r.get("type") == "call" and r.get("kind") == "model"]

    # The same month again: nothing new starts.
    third = once(ws)
    assert "requests handled: 0" in third.stdout
    assert len(reports(ws)) == 1

    # REPORT-06 still stops a second run, here from the command.
    again = run_cli(ws, "report")
    assert again.returncode == 1 and "declined (REPORT-06)" in again.stdout
    assert len(list((ws / "outputs" / "reports").glob("*.md"))) == 1


def test_the_next_month_change_builds_the_next_month(tmp_path):
    ws = make_workspace(tmp_path)
    set_today(ws, "2026-12-31")
    once(ws)
    set_today(ws, "2027-01-04")
    once(ws)
    assert [(m, s, t) for m, s, t, _ in reports(ws)] == [("2026-12", "ready", "auto")]
    status = sqlite3.connect(ws / "data" / "agent_state.db")
    summary = json.loads(
        status.execute("SELECT summary FROM reports WHERE month = '2026-12'").fetchone()[0]
    )
    status.close()
    # The sandbox has no attendance after November. Approved leave still covers its days
    # (E016 on 8 Dec, E017 from 14 to 18 Dec); every other working day is a gap, none invented.
    totals = summary["totals"]
    assert totals["present"] == 0 and totals["approved_leave"] == 6
    assert totals["data_gap"] + totals["approved_leave"] == totals["working_days"] > 0


def test_a_new_workspace_only_notes_the_month(tmp_path):
    ws = make_workspace(tmp_path)
    once(ws)  # the shipped sandbox date, 2026-12-01
    assert month_seen(ws) == "2026-12"
    assert reports(ws) == []
    assert not (ws / "outputs" / "reports").exists()


def test_a_ready_report_from_the_button_is_not_built_again_by_the_loop(tmp_path):
    ws = make_workspace(tmp_path)
    set_today(ws, "2026-11-30")
    once(ws)
    set_today(ws, "2026-12-01")
    assert run_cli(ws, "report").returncode == 0  # HR built November before the loop polled
    done = once(ws)
    assert "requests handled: 0" in done.stdout
    assert [(m, s, t) for m, s, t, _ in reports(ws)] == [("2026-11", "ready", "command")]
    assert month_seen(ws) == "2026-12"
