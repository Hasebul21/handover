"""`hr-steward report`: the monthly report started from the terminal (trigger `command`).

It needs no model and no key: code routes the request. It prints the run, the outcome and
the path. A second run for a month that is ready is declined by REPORT-06, and the same
month named twice never writes over a file.
"""

import sqlite3

from support.workspace import all_records, make_workspace, outbox, run_cli


def reports(ws):
    conn = sqlite3.connect(ws / "data" / "agent_state.db")
    try:
        return conn.execute(
            "SELECT month, status, trigger, requested_by, md_path, partial FROM reports "
            "ORDER BY report_id"
        ).fetchall()
    finally:
        conn.close()


def test_the_command_builds_the_previous_full_month_with_no_key(tmp_path):
    ws = make_workspace(tmp_path)
    done = run_cli(ws, "report")
    assert done.returncode == 0, done.stderr
    assert "report 2026-11: ready" in done.stdout
    assert "outputs/reports/leave-report-2026-11-run-" in done.stdout
    rows = reports(ws)
    assert [(r[0], r[1], r[2], r[3]) for r in rows] == [("2026-11", "ready", "command", None)]
    assert (ws / rows[0][4]).is_file()
    assert [n["template_id"] for n in outbox(ws)] == ["TPL-15"]
    assert outbox(ws)[0]["to"] == "hugo.barrow@acme.example"  # the first listed HR user
    model_calls = [
        r for r in all_records(ws) if r.get("type") == "call" and r.get("kind") == "model"
    ]
    assert model_calls == []


def test_the_command_takes_a_month_and_skips_people_not_employed_in_it(tmp_path):
    ws = make_workspace(tmp_path)
    done = run_cli(ws, "report", "--month", "2026-10")
    assert done.returncode == 0, done.stderr
    assert "report 2026-10: ready" in done.stdout
    text = (ws / reports(ws)[0][4]).read_text()
    assert "E008 was not employed in the month" in text  # joined on 12 Nov
    assert "| E002 | Leadership | 2026-10-01 | 2026-10-31 | 22 | 21 | 1 |" in text  # sick day
    assert reports(ws)[0][5] == 0  # October is clean: no data gap


def test_a_second_run_for_a_ready_month_is_declined_and_writes_nothing(tmp_path):
    ws = make_workspace(tmp_path)
    assert run_cli(ws, "report").returncode == 0
    again = run_cli(ws, "report")
    assert again.returncode == 1
    assert "report 2026-11: declined (REPORT-06)" in again.stdout
    assert len(list((ws / "outputs" / "reports").glob("*.md"))) == 1
    refused = [r for r in all_records(ws) if r.get("control") == "report_refused"]
    assert refused and refused[0]["holder_status"] == "ready"


def test_a_month_that_has_not_ended_is_refused_before_anything_starts(tmp_path):
    ws = make_workspace(tmp_path)
    done = run_cli(ws, "report", "--month", "2026-12")
    assert done.returncode == 2
    assert "2026-12 has not ended" in done.stderr
    assert not (ws / "traces").exists() or not list((ws / "traces").glob("run-*.jsonl"))


def test_a_month_not_written_yyyy_mm_is_a_usage_error(tmp_path):
    ws = make_workspace(tmp_path)
    assert run_cli(ws, "report", "--month", "November").returncode == 2
