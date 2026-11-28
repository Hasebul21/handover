"""Report outcomes beyond the scenario table, through the real loop and the real sandbox.

Each test changes one thing in a report row: the month asked for, the sender, a month
already held by another run, or a read-back that does not count to the totals. Each one
checks the status its timeline ends in (decision 30) and the `reports` row (decision 31).
"""

import copy
import json
import sqlite3
from pathlib import Path

import pytest

from hr_steward.agent.chat import read_chat
from hr_steward.evals.runner import load_rows, run_row

from support.workspace import all_records, make_workspace, outbox, run_cli

REPO = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
HUGO = "hugo.barrow@acme.example"  # E021, HR X


def typed(month_text, expect, **change):
    row = copy.deepcopy(ROWS["S-REPORT-10"])
    row["id"] = "S-REPORT-10-variant"
    key = next(iter(row["stub"]))
    extraction = row["stub"][key][1]["reply"]
    extraction["month"] = month_text
    extraction["null_reasons"]["month"] = None if month_text else "not_stated"
    row["chat"][0]["text"] = f"Generate the leave report for {month_text or 'the month'} please."
    row["expect"] = expect
    row.update(change)
    return row


def passes(row, workspace=None):
    result = run_row(row, REPO, workspace=workspace)
    assert result.status == "pass", result.problems
    return result


def test_a_month_hr_names_in_words_is_read_by_code(tmp_path):
    passes(
        typed(
            "October 2026",
            {
                "requests": [{"outcome": "completed", "rule_id": "REPORT-05"}],
                "statuses": ["Ready"],
                "reports": [{"month": "2026-10", "status": "ready", "partial": False}],
                "report_files": ["2026-10"],
                "report_skipped": [["not_employed_in_month", "E008"]],
            },
        )
    )


def test_a_month_that_has_not_ended_asks_hr_again_and_reads_nothing():
    passes(
        typed(
            "December 2026",
            {
                "requests": [{"outcome": "needs_info", "rule_id": "REPORT-01"}],
                "statuses": ["Waiting for the sender"],
                "replies": [{"template": "TPL-07", "to": HUGO}],
                "reply_contains": ["a month that has ended, such as November 2026"],
                "reports": [],
                "report_files": [],
            },
        )
    )


def test_a_report_month_the_sender_never_wrote_escalates():
    row = typed(
        "November",
        {
            "requests": [{"outcome": "escalated", "rule_id": "ROUTE-02"}],
            "statuses": ["In discussion"],
            "report_files": [],
        },
    )
    row["chat"][0]["text"] = "Generate the leave report please."  # no month in the text
    passes(row)


def test_an_hr_user_may_ask_by_email():
    row = copy.deepcopy(ROWS["S-ROUTE-06"])
    row["id"] = "S-ROUTE-06-hr"
    row["inbox"][0]["from"] = HUGO
    row["inbox"][0]["body"] = "Hi, please send me the November leave report. E021"
    row["stub"]["msg-1106"].append(
        {
            "reply": {
                "month": "November",
                "injection_suspected": False,
                "null_reasons": {"month": None},
            }
        }
    )
    row["expect"] = {
        "requests": [{"outcome": "completed", "rule_id": "REPORT-05"}],
        "statuses": ["Ready"],
        "replies": [{"template": "TPL-15", "to": HUGO}],
        "reports": [{"month": "2026-11", "status": "ready", "trigger": "button"}],
    }
    passes(row)


def test_a_read_back_that_does_not_count_to_the_totals_fails_with_a_case(monkeypatch):
    import hr_steward.tools.reports as tools

    real = tools.read_back

    def off_by_one(text):
        totals, problems = real(text)
        return {**totals, "data_gap": totals["data_gap"] + 1}, problems

    monkeypatch.setattr(tools, "read_back", off_by_one)
    row = copy.deepcopy(ROWS["S-REPORT-02"])
    row["id"] = "S-REPORT-02-mismatch"
    row["expect"] = {
        "requests": [{"outcome": "failed", "rule_id": "REPORT-05"}],
        "statuses": ["Failed"],
        "replies": [],
        "reports": [{"month": "2026-11", "status": "failed"}],
        "cases": [{"case_type": "report_mismatch", "status": "open"}],
    }
    passes(row)


def held_workspace(tmp_path, status):
    ws = make_workspace(tmp_path)
    conn = sqlite3.connect(ws / "data" / "agent_state.db")
    conn.execute(
        "INSERT INTO reports (month, run_id, request_id, status, trigger, started_at) "
        "VALUES ('2026-11', 'run-20261201-0009', 'req-20261201-0099', ?, 'auto', "
        "'2026-12-01T04:00:00+00:00')",
        (status,),
    )
    conn.commit()
    conn.close()
    return ws


def test_a_month_another_run_is_building_is_declined(tmp_path):
    ws = held_workspace(tmp_path, "running")
    done = run_cli(ws, "report")
    assert done.returncode == 1 and "declined (REPORT-06)" in done.stdout
    refused = [r for r in all_records(ws) if r.get("control") == "report_refused"]
    assert refused[0]["holder_request_id"] == "req-20261201-0099"
    assert refused[0]["holder_status"] == "running"
    assert [n["template_id"] for n in outbox(ws)] == ["TPL-12"]
    assert not (ws / "outputs" / "reports").exists()


def test_a_failed_run_frees_the_month(tmp_path):
    ws = held_workspace(tmp_path, "failed")
    assert run_cli(ws, "report").returncode == 0


def test_the_reports_row_holds_what_the_reports_page_shows(tmp_path):
    ws = make_workspace(tmp_path)
    assert run_cli(ws, "report").returncode == 0
    conn = sqlite3.connect(ws / "data" / "agent_state.db")
    conn.row_factory = sqlite3.Row
    row = dict(conn.execute("SELECT * FROM reports").fetchone())
    conn.close()
    assert row["month"] == "2026-11" and row["trigger"] == "command"
    assert row["run_id"].startswith("run-") and row["request_id"].startswith("req-")
    assert row["md_path"].endswith(".md") and row["csv_path"].endswith(".csv")
    totals = json.loads(row["totals"])
    assert (totals["headcount"], totals["approved_leave"]) == (25, 3)
    assert (totals["unapproved_absence"], totals["data_gap"]) == (1, 3)
    assert json.loads(row["flags"]) == {
        "partial_report_data_gaps": 3,
        "injection_suspected_in_source": 1,
    }
    summary = json.loads(row["summary"])
    assert set(summary) == {
        "period_start",
        "period_end",
        "totals",
        "employees",
        "review",
        "flags",
        "skipped",
    }
    assert len(summary["employees"]) == 25 and len(summary["review"]) == 4
    assert row["partial"] == 1 and row["finished_at"]


@pytest.mark.parametrize(
    "extra,status",
    [
        ({"button": "generate_report"}, "ok"),
        ({"button": "generate_report", "month": "2026-10"}, "ok"),
        ({"button": "delete_everything"}, "unreadable"),
        ({"month": "2026-10"}, "unreadable"),  # a month needs the button
        ({"button": "generate_report", "month": "October"}, "unreadable"),
    ],
)
def test_the_chat_button_file_is_checked_by_code(tmp_path, extra, status):
    path = tmp_path / "c.json"
    path.write_text(
        json.dumps(
            {
                "session_id": "chat-1",
                "hr_user": "E021",
                "timestamp": "2026-12-01T10:00:00+06:00",
                "text": "Generate",
                **extra,
            }
        )
    )
    assert read_chat(path, 2000).status == status


def test_an_employee_who_presses_the_button_is_declined():
    row = copy.deepcopy(ROWS["S-REPORT-02"])
    row["id"] = "S-REPORT-02-employee"
    row["chat"][0]["hr_user"] = "E013"
    row["expect"] = {
        "requests": [{"outcome": "declined", "rule_id": "ID-04"}],
        "statuses": ["Rejected"],
        "reports": [],
        "report_files": [],
    }
    passes(row)
