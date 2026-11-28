"""Report data read through a read-only connection, and control totals that reconcile.

The sandbox opens the SQLite file read-only (URI `mode=ro`) for every read the monthly
report makes, so a write through that connection fails. The report prints each source
query's ID (its call ID in the trace) and the rows it returned, and a table of approved
leave days by leave type whose total must equal the employee rows and the summary. Totals
that do not reconcile stop the report before any file is written: no notice, a case for HR.
The footer states the business definitions: what a leave day is, which statuses count, and
where the month starts and ends.
"""

import copy
import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

from hr_steward.evals.runner import load_rows, run_row
from hr_steward.report.classify import Employee, classify_month
from hr_steward.report.controls import control_totals
from hr_steward.report.render import (
    leave_types_from_csv,
    leave_types_from_markdown,
    read_back,
    render_csv,
    render_markdown,
)
from hr_steward.sandbox.service import create_app, read_only_connection

from support.sandbox import instant_settings, seeded

REPO = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
NOV = (date(2026, 11, 1), date(2026, 11, 30))
REPORT_READS = {"/v1/employees", "/v1/attendance", "/v1/holidays", "/v1/leave/records"}


# --- the read-only connection ---


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO company_holidays (holiday_date, name) VALUES ('2026-11-20', 'x')",
        "UPDATE attendance SET status = 'present'",
        "DELETE FROM leave_records",
        "CREATE TABLE extra (x)",
    ],
)
def test_a_write_through_the_report_connection_fails(tmp_path, sql):
    db = seeded(tmp_path)
    conn = read_only_connection(db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0] > 0
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            conn.execute(sql)
    finally:
        conn.close()
    check = sqlite3.connect(db)
    assert check.execute("SELECT COUNT(*) FROM leave_records").fetchone()[0] > 0
    check.close()


def test_the_report_connection_never_creates_a_missing_file(tmp_path):
    with pytest.raises(sqlite3.OperationalError):
        read_only_connection(tmp_path / "missing.db")
    assert not (tmp_path / "missing.db").exists()


def test_every_read_the_report_makes_uses_the_read_only_connection(tmp_path):
    app = create_app(seeded(tmp_path), settings=instant_settings())
    found = {}
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path in REPORT_READS:
            calls = {d.call for d in route.dependant.dependencies}
            found[route.path] = any(getattr(c, "__name__", "") == "read_connection" for c in calls)
    assert found == dict.fromkeys(REPORT_READS, True)


# --- control totals ---


def with_leave():
    people = [
        Employee("E001", "Data", "2020-01-01", None),
        Employee("E002", "Ops", "2020-01-01", None),
    ]
    attendance = {
        "E001": [{"work_date": "2026-11-02", "status": "present"}],
        "E002": [{"work_date": "2026-11-02", "status": "present"}],
    }
    records = [
        {
            "employee_id": "E001",
            "status": "approved",
            "leave_type": "annual",
            "start_date": "2026-11-03",
            "end_date": "2026-11-04",
        },
        {
            "employee_id": "E002",
            "status": "approved",
            "leave_type": "sick",
            "start_date": "2026-11-05",
            "end_date": "2026-11-05",
        },
        {
            "employee_id": "E002",
            "status": "pending",
            "leave_type": "annual",
            "start_date": "2026-11-06",
            "end_date": "2026-11-06",
        },
    ]
    return classify_month(
        people,
        attendance,
        leave_records=records,
        holidays={},
        first=NOV[0],
        last=NOV[1],
        failed_ids=set(),
    )


QUERIES = [
    {"query_id": "c-0002", "source": "employee_list", "rows": 2},
    {"query_id": "c-0003", "source": "attendance", "employee_id": "E001", "rows": 1},
    {"query_id": "c-0004", "source": "attendance", "employee_id": "E002", "rows": 1},
    {"query_id": "c-0005", "source": "approved_leave_records", "rows": 2},
]


def report(data=None, queries=QUERIES):
    return (data or with_leave()).as_report(
        month="2026-11",
        run_id="run-20261201-0001",
        request_id="req-20261201-0001",
        trigger="command",
        flags=[],
        skipped=[],
        queries=queries,
    )


def test_leave_days_by_type_add_up_to_the_employee_rows_and_the_summary():
    controls = report()["controls"]
    assert controls["leave_by_type"] == {"annual": 2, "sick": 1}
    assert controls["leave_days"] == {"by_type": 3, "employee_rows": 3, "summary": 3}
    assert controls["queries"] == 4 and controls["rows"] == 6
    assert controls["reconciles"] is True and controls["problems"] == []


@pytest.mark.parametrize(
    "tamper,problem",
    [
        (lambda r: r["totals"].update(approved_leave=4), "summary"),
        (lambda r: r["employees"][0]["leave_by_type"].update(annual=1), "E001"),
        (lambda r: r["employees"][1].update(approved_leave=2), "E002"),
        (lambda r: r["employees"][0].update(present=0), "E001"),
    ],
)
def test_totals_that_do_not_reconcile_are_named(tamper, problem):
    data = report()
    tamper(data)
    controls = control_totals(data)
    assert controls["reconciles"] is False
    assert any(problem in p for p in controls["problems"]), controls["problems"]


def test_the_report_prints_each_query_id_its_rows_and_the_leave_types():
    text = render_markdown(report())
    section = text.split("## Control totals", 1)[1].split("\n## ", 1)[0]
    assert (
        text.index("## Needs HR review") < text.index("## Control totals") < text.index("## Footer")
    )
    assert "| c-0002 | employee list | 2 |" in section
    assert "| c-0003 | attendance of E001 | 1 |" in section
    assert "| c-0005 | approved leave records | 2 |" in section
    assert "| All queries | 4 queries | 6 |" in section
    assert "| annual | 2 |" in section and "| sick | 1 |" in section
    assert "| All leave types | 3 |" in section
    assert "run-20261201-0001" in section
    assert leave_types_from_markdown(text) == {"annual": 2, "sick": 1}


def test_a_failed_read_shows_as_failed_not_as_zero_rows():
    queries = [
        *QUERIES[:2],
        {"query_id": "c-0004", "source": "attendance", "employee_id": "E002", "rows": None},
        QUERIES[3],
    ]
    text = render_markdown(report(queries=queries))
    assert "| c-0004 | attendance of E002 | read failed |" in text
    assert "| All queries | 4 queries | 5 |" in text


def test_the_csv_carries_the_leave_types_and_reads_them_back():
    text = render_csv(report())
    assert "leave_type,,,,approved_leave,,annual,2" in text
    assert leave_types_from_csv(text) == {"annual": 2, "sick": 1}
    assert read_back(text)[1] == []


def test_a_changed_leave_type_row_in_the_csv_is_a_problem():
    text = render_csv(report()).replace(
        "leave_type,,,,approved_leave,,annual,2", "leave_type,,,,approved_leave,,annual,3"
    )
    assert any("leave type" in p for p in read_back(text)[1])


def test_the_footer_states_the_business_definitions():
    footer = render_markdown(report()).split("## Footer", 1)[1]
    assert "Month: 2026-11-01 to 2026-11-30, both days included" in footer
    assert "Leave day:" in footer and "approved leave record" in footer
    assert "Statuses: leave records with status approved count" in footer
    assert "pending and rejected" in footer
    for word in ("should", "recommend", "warning", "discipline", "reason:"):
        assert word not in footer.lower()


# --- through the real loop ---


def run(row, tmp_path):
    result = run_row(row, REPO, workspace=tmp_path)
    assert result.status == "pass", result.problems
    return tmp_path


def test_each_query_id_in_the_report_is_a_read_in_the_trace_with_that_many_rows(tmp_path):
    ws = run(copy.deepcopy(ROWS["S-REPORT-02"]), tmp_path)
    text = next((ws / "outputs" / "reports").glob("*.md")).read_text()
    section = text.split("## Control totals", 1)[1].split("\n## ", 1)[0]
    listed = {}
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 3 and cells[0].startswith("c-"):
            listed[cells[0]] = (cells[1], int(cells[2]))
    trace = [
        json.loads(line)
        for path in (ws / "traces").glob("run-*.jsonl")
        for line in path.read_text().splitlines()
    ]
    names = {r["call_id"]: r.get("name") for r in trace if r.get("state") == "proposed"}
    done = {r["call_id"] for r in trace if r.get("state") == "completed"}
    assert len(listed) == 1 + 25 + 1
    sandbox = sqlite3.connect(ws / "data" / "hr_sandbox.db")
    for call_id, (source, rows) in listed.items():
        assert call_id in done
        if source == "employee list":
            assert names[call_id] == "list_employees"
            assert rows == sandbox.execute("SELECT COUNT(*) FROM employees").fetchone()[0]
        elif source.startswith("attendance of "):
            assert names[call_id] == "read_attendance"
            employee = source.removeprefix("attendance of ")
            assert (
                rows
                == sandbox.execute(
                    "SELECT COUNT(*) FROM attendance WHERE employee_id = ? "
                    "AND work_date BETWEEN '2026-11-01' AND '2026-11-30'",
                    (employee,),
                ).fetchone()[0]
            )
        else:
            assert names[call_id] == "get_leave_records"
    sandbox.close()
    checks = [r for r in trace if r.get("control") == "report_reconciled"]
    assert len(checks) == 1 and checks[0]["reconciles"] is True
    assert checks[0]["leave_days"]["by_type"] == checks[0]["leave_days"]["summary"]


def test_totals_that_do_not_reconcile_send_nothing_and_save_a_case(monkeypatch, tmp_path):
    import hr_steward.agent.report as handler

    real = handler.classify_month

    def off_by_one(*args, **kwargs):
        data = real(*args, **kwargs)
        data.totals["approved_leave"] += 1
        return data

    monkeypatch.setattr(handler, "classify_month", off_by_one)
    row = copy.deepcopy(ROWS["S-REPORT-02"])
    row["id"] = "S-REPORT-02-unreconciled"
    row["expect"] = {
        "requests": [{"outcome": "failed", "rule_id": "REPORT-05"}],
        "statuses": ["Failed"],
        "replies": [],
        "reports": [{"month": "2026-11", "status": "failed"}],
        "report_files": [],
        "cases": [{"case_type": "report_unreconciled", "status": "open"}],
    }
    ws = run(row, tmp_path)
    trace = [
        json.loads(line)
        for path in (ws / "traces").glob("run-*.jsonl")
        for line in path.read_text().splitlines()
    ]
    check = next(r for r in trace if r.get("control") == "report_reconciled")
    assert check["reconciles"] is False and check["problems"]
    names = {r.get("name") for r in trace if r.get("state") == "proposed"}
    assert "generate_report" not in names
