"""Leave runs unattended: an approval needs no person, and a shortfall is a case file, not a
wait. The approved record is the one the monthly report and the meeting feature will read.
"""

import asyncio
import json
import sqlite3
from pathlib import Path

from hr_steward.evals.runner import load_rows, run_row
from hr_steward.runtime.sandbox_client import SandboxClient
from hr_steward.runtime.trace import read_trace

from support.sandbox import instant_settings

REPO = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}


def run_in(tmp_path, row_id):
    result = run_row(ROWS[row_id], REPO, workspace=tmp_path)
    assert result.status == "pass", result.problems
    records = []
    for run_id in result.run_ids:
        records.extend(read_trace(tmp_path / "traces" / f"{run_id}.jsonl").records)
    return records


def controls(records, name):
    return [r for r in records if r.get("control") == name]


def query(db, sql, *args):
    conn = sqlite3.connect(db)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def test_s_leave_01_completes_with_zero_human_touchpoints(tmp_path):
    records = run_in(tmp_path, "S-LEAVE-01")

    (end,) = controls(records, "request_end")
    assert end["outcome"] == "completed"
    assert end["human_touchpoints"] == 0
    assert controls(records, "approval") == []
    assert query(
        tmp_path / "data" / "agent_state.db", "SELECT count(*) FROM pending_approvals"
    ) == [(0,)]


def test_s_leave_02_ends_as_an_escalated_case_file_and_not_as_a_wait(tmp_path):
    records = run_in(tmp_path, "S-LEAVE-02")
    state = tmp_path / "data" / "agent_state.db"

    (end,) = controls(records, "request_end")
    assert end["outcome"] == "escalated"
    assert end["human_touchpoints"] == 0
    # The request is over: the run summary is written and the inbox file is finished with.
    assert controls(records, "run_summary")
    assert query(state, "SELECT disposition FROM inbox_files") != []
    assert query(state, "SELECT count(*) FROM pending_approvals") == [(0,)]
    # The case file is on disk, open, with HR Y, and the request names it.
    case_path = tmp_path / "outputs" / "cases" / end["case_file"]
    case = json.loads(case_path.read_text(encoding="utf-8"))
    assert case["status"] == "open"
    assert case["assigned_to"] == ["E022"]
    assert case["request_id"] == end["request_id"]
    assert case["detail"]["changes_balance"] is False


def test_the_approved_record_is_what_the_report_and_meetings_will_read(tmp_path):
    records = run_in(tmp_path, "S-LEAVE-01")
    (end,) = controls(records, "request_end")
    box = SandboxClient.in_process(tmp_path / "data" / "hr_sandbox.db", settings=instant_settings())

    async def read():
        try:
            return await box.get_leave_records(
                {
                    "employee_id": "E006",
                    "start": "2026-12-01",
                    "end": "2026-12-31",
                    "status": "approved",
                }
            )
        finally:
            await box.aclose()

    (record,) = asyncio.run(read()).data["records"]
    assert record["status"] == "approved"
    assert record["request_id"] == end["request_id"]
    assert record["working_days"] == 5
    assert record["counted_days"] == end["counted_days"]


def test_the_approver_lookup_says_what_it_is_for(tmp_path):
    records = run_in(tmp_path, "S-LEAVE-02")

    lookups = [
        r
        for r in records
        if r.get("type") == "call"
        and r.get("name") == "find_employee"
        and r.get("state") == "proposed"
        and (r.get("args_redacted") or {}).get("employee_id") == "E022"
    ]
    assert [r["reason"] for r in lookups] == ["Find the approver's official address."]
