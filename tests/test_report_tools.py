"""The report's write and read-back tools, and the scope hooks that hold its calls.

`generate_report` renders both files in code and writes them only under outputs/reports/,
never over a file (REPORT-07). `read_report` reads them back, checks each digest and
computes the totals again from the files (REPORT-05). The scope hooks deny an attendance
read for an ID this request's employee call did not return (REPORT-03), a range outside
the month (REPORT-02) and a report for another month (REPORT-07).
"""

import asyncio
from datetime import date

import pytest

from hr_steward.agent.scope import RequestScope
from hr_steward.policy.rules import load_rules
from hr_steward.report.classify import Employee, classify_month
from hr_steward.runtime.hooks import SKIP, CallContext
from hr_steward.runtime.tools import ToolError, ToolRegistry
from hr_steward.tools.reports import ReportTools

from support.rules import SHIPPED

RULES = load_rules(SHIPPED)
REQ = "req-20261201-0001"
RUN = "run-20261201-0001"
NOV = (date(2026, 11, 1), date(2026, 11, 30))


def report(run_id=RUN):
    rows = [
        {"work_date": f"2026-11-{d:02d}", "status": "present"}
        for d in range(1, 31)
        if date(2026, 11, d).weekday() < 5 and d != 16
    ]
    data = classify_month(
        [Employee("E001", "Leadership", "2020-01-06", None)],
        {"E001": rows},
        leave_records=[],
        holidays={"2026-11-16": "Foundation Day"},
        first=NOV[0],
        last=NOV[1],
        failed_ids=set(),
    )
    return data.as_report(
        month="2026-11", run_id=run_id, request_id=REQ, trigger="command", flags=[], skipped=[]
    )


def tools(tmp_path, run_id=RUN):
    return ReportTools(root=tmp_path, rules=RULES, run_id=lambda: run_id)


def run(coro):
    return asyncio.run(coro)


def test_the_tools_are_registered_with_their_catalogue_effects(tmp_path):
    registry = ToolRegistry()
    tools(tmp_path).register(registry)
    assert registry.get("generate_report").effect.value == "reversible_write"
    assert registry.get("read_report").effect.value == "read"


def test_the_report_is_written_as_markdown_and_csv_under_outputs_reports(tmp_path):
    result = run(tools(tmp_path).generate_report({"report": report(), "request_id": REQ}))
    data = result.data
    assert data["md_path"] == f"outputs/reports/leave-report-2026-11-{RUN}.md"
    assert data["csv_path"] == f"outputs/reports/leave-report-2026-11-{RUN}.csv"
    assert (tmp_path / data["md_path"]).read_text().startswith("# Monthly leave report: 2026-11")
    assert (tmp_path / data["csv_path"]).read_text().startswith("record,employee_id")
    assert result.summary == "report for 2026-11 written as md and csv"


def test_the_report_never_writes_over_a_file(tmp_path):
    box = tools(tmp_path)
    run(box.generate_report({"report": report(), "request_id": REQ}))
    with pytest.raises(ToolError):
        run(box.generate_report({"report": report(), "request_id": REQ}))


def test_a_report_for_another_run_is_refused(tmp_path):
    with pytest.raises(ToolError):
        run(
            tools(tmp_path).generate_report(
                {"report": report("run-20261201-0009"), "request_id": REQ}
            )
        )


def test_a_report_for_another_request_is_refused(tmp_path):
    with pytest.raises(ToolError):
        run(
            tools(tmp_path).generate_report({"report": report(), "request_id": "req-20261201-0002"})
        )


def test_the_read_back_matches_and_gives_the_totals_from_both_files(tmp_path):
    box = tools(tmp_path)
    written = run(box.generate_report({"report": report(), "request_id": REQ})).data
    back = run(box.read_report(written)).data
    assert back["matches"] is True
    assert back["problems"] == []
    assert back["csv_totals"] == report()["totals"]
    for key in ("headcount", "approved_leave", "unapproved_absence", "data_gap"):
        assert back["md_totals"][key] == report()["totals"][key]


def test_a_changed_file_fails_the_read_back(tmp_path):
    box = tools(tmp_path)
    written = run(box.generate_report({"report": report(), "request_id": REQ})).data
    path = tmp_path / written["csv_path"]
    path.write_text(path.read_text().replace(",present,", ",data_gap,", 1))
    back = run(box.read_report(written)).data
    assert back["matches"] is False


@pytest.mark.parametrize(
    "path", ["outputs/cases/x.md", "../leave-report-2026-11-run-20261201-0001.md", "/etc/passwd"]
)
def test_the_read_back_reads_only_report_files(tmp_path, path):
    box = tools(tmp_path)
    written = run(box.generate_report({"report": report(), "request_id": REQ})).data
    with pytest.raises(ToolError):
        run(box.read_report({**written, "md_path": path}))


# --- the scope hooks ---


def ctx(name, args, request_id=REQ):
    return CallContext(
        kind="tool",
        name=name,
        args=args,
        effect=None,
        request_id=request_id,
        feature="report",
        route="leave_report",
        step=1,
    )


def check(scope, name, args):
    """The first hook that does not skip: its rule and its answer."""
    for hook in scope.hooks():
        answer = hook.check(ctx(name, args))
        if answer is not SKIP:
            if answer is not None:
                return hook.rule_id, answer
    return None


def granted():
    scope = RequestScope()
    scope.grant_report(REQ, "2026-11", "2026-11-01", "2026-11-30", ["E001", "E002"])
    return scope


def test_an_attendance_read_for_an_id_the_employee_call_returned_passes():
    assert (
        check(
            granted(),
            "read_attendance",
            {"employee_id": "E001", "start": "2026-11-01", "end": "2026-11-30"},
        )
        is None
    )


def test_an_attendance_read_for_another_id_is_denied_and_listed_as_skipped():
    scope = granted()
    denied = check(
        scope,
        "read_attendance",
        {"employee_id": "E099", "start": "2026-11-01", "end": "2026-11-30"},
    )
    assert denied[0] == "REPORT-03"
    assert scope.report_denials(REQ) == [
        {"what": "attendance_read_denied", "employee_id": "E099", "rule_id": "REPORT-03"}
    ]


def test_an_attendance_read_before_any_employee_call_is_denied():
    scope = RequestScope()
    denied = check(
        scope,
        "read_attendance",
        {"employee_id": "E001", "start": "2026-11-01", "end": "2026-11-30"},
    )
    assert denied[0] == "REPORT-03"


def test_a_range_outside_the_month_is_denied():
    denied = check(
        granted(),
        "read_attendance",
        {"employee_id": "E001", "start": "2026-10-25", "end": "2026-11-30"},
    )
    assert denied[0] == "REPORT-02"


def test_leave_records_for_ids_outside_the_list_are_denied():
    denied = check(
        granted(),
        "get_leave_records",
        {"employee_ids": ["E001", "E003"], "start": "2026-11-01", "end": "2026-11-30"},
    )
    assert denied[0] == "REPORT-03"


def test_a_leave_record_read_for_one_employee_is_not_a_report_read():
    # The leave feature's overlap check reads one employee's records with no grant.
    assert check(RequestScope(), "get_leave_records", {"employee_id": "E006"}) is None


def test_a_report_for_another_month_is_denied():
    other = report()
    other["month"] = "2026-10"
    denied = check(granted(), "generate_report", {"report": other, "request_id": REQ})
    assert denied[0] == "REPORT-07"


def test_a_report_naming_an_employee_outside_the_list_is_denied():
    extra = report()
    extra["employees"][0]["employee_id"] = "E099"
    denied = check(granted(), "generate_report", {"report": extra, "request_id": REQ})
    assert denied[0] == "REPORT-07"


def test_the_grant_ends_with_the_request():
    scope = granted()
    scope.close(REQ)
    denied = check(
        scope,
        "read_attendance",
        {"employee_id": "E001", "start": "2026-11-01", "end": "2026-11-30"},
    )
    assert denied[0] == "REPORT-03"
