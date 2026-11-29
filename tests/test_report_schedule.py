"""Scheduled report runs: a cursor, a run record and a heartbeat.

- The cursor is the last month the scheduled run finished. The run builds the month after
  it once that month has ended, so a month the loop missed is built later, not skipped.
- The run record of the scheduled run is `running` while it works and `done` when it ends.
  A crash leaves `running`. The next run changes it to `maybe_done`, says so in its trace
  and on the terminal, resumes the same request, and never sends the notice twice.
- The heartbeat holds the last check and the last successful scheduled run. `handover
  run` prints it.
"""

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import yaml

from handover.agent.report_store import ReportStore
from handover.state import AgentState

from support.workspace import all_records, clean_env, make_workspace, outbox, run_cli


def report_notices(ws) -> list[str]:
    # The loop also sends HR the daily summary (TPL-20) when the sandbox day changes. It has
    # its own tests, so only the report's notices are counted here.
    return [n["template_id"] for n in outbox(ws) if n["template_id"] != "TPL-20"]


CHILD = Path(__file__).parent / "support" / "report_crash_child.py"


def set_today(ws, day: str) -> None:
    path = ws / "rules" / "rules.yaml"
    data = yaml.safe_load(path.read_text())
    data["clock"]["today"] = day
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def once(ws):
    done = run_cli(ws, "run", "--once", "--model", "stub")
    assert done.returncode == 0, done.stderr
    return done


def store(ws):
    state = AgentState.create(ws / "data" / "agent_state.db")
    return state, ReportStore(state)


def marks(ws):
    state, reports = store(ws)
    try:
        return reports.cursor(), reports.run_record(), reports.heartbeat()
    finally:
        state.close()


def report_rows(ws):
    conn = sqlite3.connect(ws / "data" / "agent_state.db")
    try:
        return conn.execute(
            "SELECT month, status, trigger, request_id FROM reports ORDER BY report_id"
        ).fetchall()
    finally:
        conn.close()


def crash(ws, mode: str) -> None:
    proc = subprocess.run(
        [sys.executable, str(CHILD), mode],
        cwd=ws,
        env=clean_env(),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 9, proc.stdout + proc.stderr


# --- the cursor ---


def test_a_new_workspace_starts_its_cursor_at_the_month_before_today(tmp_path):
    ws = make_workspace(tmp_path)
    set_today(ws, "2026-11-30")
    once(ws)
    cursor, record, _ = marks(ws)
    assert cursor == "2026-10" and record is None
    assert report_rows(ws) == []


def test_a_month_the_loop_missed_is_built_later_not_skipped(tmp_path):
    ws = make_workspace(tmp_path)
    set_today(ws, "2026-11-30")
    once(ws)
    set_today(ws, "2027-01-04")  # the loop did not run in December
    done = once(ws)
    rows = report_rows(ws)
    assert [(m, s, t) for m, s, t, _ in rows] == [
        ("2026-11", "ready", "auto"),
        ("2026-12", "ready", "auto"),
    ]
    assert "requests handled: 2" in done.stdout
    cursor, record, _ = marks(ws)
    assert cursor == "2026-12"
    assert (record["month"], record["state"], record["outcome"]) == ("2026-12", "done", "completed")
    triggers = [r for r in all_records(ws) if r.get("control") == "report_trigger"]
    assert [(t["month"], t["cursor"]) for t in triggers] == [
        ("2026-11", "2026-10"),
        ("2026-12", "2026-11"),
    ]
    assert report_notices(ws) == ["TPL-15", "TPL-15"]

    again = once(ws)
    assert "requests handled: 0" in again.stdout and len(report_rows(ws)) == 2


def test_a_month_hr_already_built_moves_the_cursor_without_a_second_report(tmp_path):
    ws = make_workspace(tmp_path)
    set_today(ws, "2026-11-30")
    once(ws)
    set_today(ws, "2026-12-01")
    assert run_cli(ws, "report").returncode == 0
    once(ws)
    assert [(m, s, t) for m, s, t, _ in report_rows(ws)] == [("2026-11", "ready", "command")]
    cursor, record, _ = marks(ws)
    assert cursor == "2026-11" and record is None


# --- the run record ---


def test_a_finished_scheduled_run_is_recorded_done(tmp_path):
    ws = make_workspace(tmp_path)
    set_today(ws, "2026-11-30")
    once(ws)
    set_today(ws, "2026-12-01")
    once(ws)
    _, record, _ = marks(ws)
    request_id = report_rows(ws)[0][3]
    assert record["state"] == "done" and record["outcome"] == "completed"
    assert record["month"] == "2026-11" and record["request_id"] == request_id
    assert record["run_id"].startswith("run-") and record["finished_at"]


def test_a_crash_mid_read_leaves_maybe_done_and_the_next_run_finishes_once(tmp_path, results_dir):
    ws = make_workspace(tmp_path)
    set_today(ws, "2026-11-30")
    once(ws)
    set_today(ws, "2026-12-01")
    crash(ws, "mid_read")
    _, record, _ = marks(ws)
    assert record["state"] == "running" and record["month"] == "2026-11"
    crashed_run, crashed_request = record["run_id"], record["request_id"]

    after = once(ws)
    assert (
        f"previous report run {crashed_run} for 2026-11 may have finished (maybe_done)"
        in after.stdout
    )
    said = [r for r in all_records(ws) if r.get("control") == "report_run_maybe_done"]
    assert len(said) == 1
    assert (said[0]["previous_run_id"], said[0]["month"]) == (crashed_run, "2026-11")
    assert said[0]["request_id"] == crashed_request
    _, record, heartbeat = marks(ws)
    assert record["state"] == "done" and record["outcome"] == "completed"
    assert record["request_id"] == crashed_request  # the same request, resumed
    assert [(m, s) for m, s, _, _ in report_rows(ws)] == [("2026-11", "ready")]
    assert len(list((ws / "outputs" / "reports").glob("*.md"))) == 1
    assert report_notices(ws) == ["TPL-15"]
    assert heartbeat["last_success_month"] == "2026-11"
    _save(results_dir, "crash-mid-read", ws, after.stdout)


def test_a_crash_after_the_notice_does_not_send_it_twice(tmp_path, results_dir):
    ws = make_workspace(tmp_path)
    set_today(ws, "2026-11-30")
    once(ws)
    set_today(ws, "2026-12-01")
    crash(ws, "after_notice")
    assert report_notices(ws) == ["TPL-15"]  # the notice went out
    _, record, _ = marks(ws)
    assert record["state"] == "running"

    after = once(ws)
    assert "may have finished (maybe_done)" in after.stdout
    assert report_notices(ws) == ["TPL-15"]  # still one notice
    assert [(m, s) for m, s, _, _ in report_rows(ws)] == [("2026-11", "ready")]
    assert len(list((ws / "outputs" / "reports").glob("*.md"))) == 1
    records = all_records(ws)
    ends = [r for r in records if r.get("control") == "request_end"]
    assert ends[-1]["outcome"] == "completed"
    assert not [r for r in records if r.get("control") == "report_refused"]
    _, record, _ = marks(ws)
    assert record["state"] == "done" and record["outcome"] == "completed"
    cursor, _, _ = marks(ws)
    assert cursor == "2026-11"
    _save(results_dir, "crash-after-notice", ws, after.stdout)


# --- the heartbeat ---


def test_the_heartbeat_shows_the_last_successful_run(tmp_path):
    ws = make_workspace(tmp_path)
    set_today(ws, "2026-11-30")
    first = once(ws)
    assert "report heartbeat: no successful scheduled report run yet" in first.stdout
    _, _, heartbeat = marks(ws)
    assert heartbeat["last_check_at"] and heartbeat.get("last_success_at") is None

    set_today(ws, "2026-12-01")
    second = once(ws)
    _, record, heartbeat = marks(ws)
    assert heartbeat["last_success_run_id"] == record["run_id"]
    assert heartbeat["last_success_month"] == "2026-11"
    assert heartbeat["last_success_at"] == record["finished_at"]
    assert (
        f"report heartbeat: last successful scheduled run {record['run_id']} for 2026-11 "
        f"at {record['finished_at']}" in second.stdout
    )


def _save(results_dir, name, ws, stdout):
    if results_dir is None:
        return
    out = results_dir / "report-schedule" / name
    out.mkdir(parents=True, exist_ok=True)
    (out / "stdout.txt").write_text(stdout)
    state, reports = store(ws)
    try:
        detail = {
            "cursor": reports.cursor(),
            "run_record": reports.run_record(),
            "heartbeat": reports.heartbeat(),
            "reports": [list(r) for r in report_rows(ws)],
            "outbox": report_notices(ws),
        }
    finally:
        state.close()
    (out / "state.json").write_text(json.dumps(detail, indent=2))
    for path in sorted((ws / "traces").glob("run-*.jsonl")):
        (out / path.name).write_text(path.read_text())
