"""Rule cases for the monthly report, REPORT-01 to REPORT-09.

Every case calls the narrow code that owns the rule. The scope hooks decide REPORT-02,
REPORT-03 and REPORT-07. The month, class, total, report store and render functions decide
the others. No case needs the sandbox, so none of them runs a whole request.

REPORT-09 has no code that returns a decision. The renderer simply never receives a reason.
Its cases render a report from attendance rows that carry a note, and the rule counts as
deciding when a note existed and the files do not show it.
"""

import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from handover.agent.report_store import ReportStore
from handover.agent.scope import RequestScope
from handover.evals.rule_cases import NONE, fires, quiet
from handover.report.classify import CLASSES, Employee, MonthData, classify_month
from handover.report.controls import control_totals
from handover.report.month import MonthError, month_bounds, resolve_month
from handover.report.render import csv_escape, render_csv, render_markdown
from handover.runtime.hooks import SKIP, CallContext
from handover.state import AgentState

TODAY = date(2026, 12, 1)
MONTH = "2026-11"
FIRST, LAST = month_bounds(MONTH)
HOLIDAYS = {"2026-11-16": "Foundation Day"}
REQUEST = "req-20261201-0001"
IDS = ["E001", "E018"]
WEEKDAYS = [
    f"2026-11-{d:02d}"
    for d in range(1, 31)
    if date(2026, 11, d).weekday() < 5 and f"2026-11-{d:02d}" not in HOLIDAYS
]


# --- the scope hooks: REPORT-02, REPORT-03, REPORT-07 ---


def _call(name: str, args: dict[str, Any]) -> CallContext:
    return CallContext(
        kind="tool",
        name=name,
        args=args,
        effect=None,
        request_id=REQUEST,
        feature="report",
        route="report_request",
        step=1,
    )


def _granted() -> RequestScope:
    scope = RequestScope()
    scope.grant_report(REQUEST, MONTH, FIRST.isoformat(), LAST.isoformat(), IDS)
    return scope


def _denied_by(scope: RequestScope, name: str, args: dict[str, Any]) -> str:
    """The rule of the first scope hook that denies the call, or NONE when all pass."""
    for hook in scope.hooks():
        answer = hook.check(_call(name, args))
        if answer is not SKIP and answer is not None:
            return hook.rule_id
    return NONE


def _read(employee_id: str, start: str, end: str) -> dict[str, Any]:
    return {"employee_id": employee_id, "start": start, "end": end}


def _report(month: str, ids: list[str]) -> dict[str, Any]:
    return {"report": {"month": month, "employees": [{"employee_id": i} for i in ids]}}


@fires("REPORT-02", via="hook")
def report_02_read_reaches_into_december() -> str:
    # The person is on the list, but the range runs one day past the end of November.
    return _denied_by(_granted(), "read_attendance", _read("E018", "2026-11-01", "2026-12-01"))


@quiet("REPORT-02", via="hook")
def report_02_read_ends_on_the_last_day() -> str:
    return _denied_by(_granted(), "read_attendance", _read("E018", "2026-11-01", "2026-11-30"))


@fires("REPORT-03", via="hook")
def report_03_read_for_a_person_not_on_the_list() -> str:
    # The range is inside the month, so only the list of IDs stops the read.
    return _denied_by(_granted(), "read_attendance", _read("E099", "2026-11-01", "2026-11-30"))


@quiet("REPORT-03", via="hook")
def report_03_read_for_a_person_on_the_list() -> str:
    return _denied_by(_granted(), "read_attendance", _read("E001", "2026-11-01", "2026-11-30"))


@fires("REPORT-07", via="hook")
def report_07_report_for_another_month() -> str:
    return _denied_by(_granted(), "generate_report", _report("2026-10", IDS))


@quiet("REPORT-07", via="hook")
def report_07_report_for_the_granted_month() -> str:
    return _denied_by(_granted(), "generate_report", _report(MONTH, IDS))


# --- REPORT-01: the month ---


def _month_decision(text: str | None) -> str:
    """REPORT-01 decides when the month text is refused, and HR is asked again."""
    try:
        resolve_month(text, TODAY)
    except MonthError:
        return "REPORT-01"
    return NONE


@fires("REPORT-01", via="function")
def report_01_month_that_has_not_ended() -> str:
    return _month_decision("December 2026")


@quiet("REPORT-01", via="function")
def report_01_month_that_has_ended() -> str:
    return _month_decision("November")


# --- REPORT-04 and REPORT-05: the day classes and the totals ---


def _employee(employee_id: str = "E018") -> Employee:
    return Employee(employee_id, "Data", "2020-01-06", None)


def _month(skip: set[str], extra: list[dict[str, Any]], leave: list[dict[str, Any]]) -> MonthData:
    rows = [{"work_date": d, "status": "present"} for d in WEEKDAYS if d not in skip]
    return classify_month(
        [_employee()],
        {"E018": rows + extra},
        leave_records=leave,
        holidays=HOLIDAYS,
        first=FIRST,
        last=LAST,
        failed_ids=set(),
    )


def _as_report(data: MonthData) -> dict[str, Any]:
    return data.as_report(
        month=MONTH,
        run_id="run-20261201-0001",
        request_id=REQUEST,
        trigger="button",
        flags=[],
        skipped=[],
    )


def _class_decision(data: MonthData) -> str:
    """REPORT-04 decides when a working day that was not present gets one of its classes."""
    working = (d for e in data.employees for d in e.days if d.cls != "weekend_or_holiday")
    return "REPORT-04" if any(d.cls in CLASSES for d in working) else NONE


@fires("REPORT-04", via="function")
def report_04_absent_day_gets_a_class() -> str:
    data = _month({"2026-11-18"}, [{"work_date": "2026-11-18", "status": "absent"}], [])
    return _class_decision(data)


@quiet("REPORT-04", via="function")
def report_04_every_working_day_is_present() -> str:
    return _class_decision(_month(set(), [], []))


def _totals_decision(report: dict[str, Any]) -> str:
    """REPORT-05 decides when the totals do not reconcile: nothing is written or sent."""
    return NONE if control_totals(report)["reconciles"] else "REPORT-05"


def _leave_report() -> dict[str, Any]:
    leave = [
        {
            "employee_id": "E018",
            "leave_type": "annual",
            "start_date": "2026-11-18",
            "end_date": "2026-11-19",
            "status": "approved",
        }
    ]
    absent = [{"work_date": d, "status": "absent"} for d in ("2026-11-18", "2026-11-19")]
    return _as_report(_month({"2026-11-18", "2026-11-19"}, absent, leave))


@fires("REPORT-05", via="function")
def report_05_summary_leave_total_is_one_too_high() -> str:
    report = _leave_report()
    report["totals"]["approved_leave"] += 1
    return _totals_decision(report)


@quiet("REPORT-05", via="function")
def report_05_totals_agree_three_ways() -> str:
    return _totals_decision(_leave_report())


# --- REPORT-06: one run per month ---


def _second_claim(first_run_ends: str | None) -> str:
    """Claim a month twice from two requests. REPORT-06 decides when the second is refused."""
    with tempfile.TemporaryDirectory() as folder:
        with AgentState.create(Path(folder) / "agent_state.db") as state:
            store = ReportStore(state)
            kwargs = {"trigger": "button", "requested_by": "E001"}
            store.claim(MONTH, run_id="run-1", request_id="req-1", **kwargs)
            if first_run_ends is not None:
                store.finish("req-1", MONTH, first_run_ends)
            claim = store.claim(MONTH, run_id="run-2", request_id="req-2", **kwargs)
    return NONE if claim.ok else "REPORT-06"


@fires("REPORT-06", via="function")
def report_06_second_run_while_the_first_is_running() -> str:
    return _second_claim(None)


@quiet("REPORT-06", via="function")
def report_06_second_run_after_the_first_failed() -> str:
    return _second_claim("failed")


# --- REPORT-08: CSV escape ---


def _escape_decision(cell: str) -> str:
    """REPORT-08 decides when a cell is changed before it is written."""
    return "REPORT-08" if csv_escape(cell) != cell else NONE


@fires("REPORT-08", via="function")
def report_08_cell_starts_with_equals() -> str:
    return _escape_decision("=HYPERLINK(1)")


@quiet("REPORT-08", via="function")
def report_08_cell_is_a_plain_id() -> str:
    return _escape_decision("E018")


# --- REPORT-09: no absence reasons ---

NOTE = "stayed home with a sick child"


def _reasons_decision(note: str | None) -> str:
    """An absent row may carry a note. REPORT-09 decides when a note existed and neither file
    shows it, while the absence itself is in the report."""
    row = {"work_date": "2026-11-18", "status": "absent"}
    if note is not None:
        row["note"] = note
    data = _month({"2026-11-18"}, [row], [])
    report = _as_report(data)
    text = render_markdown(report) + render_csv(report)
    listed = any(item["day"] == "2026-11-18" for item in report["review"])
    withheld = note is not None and note not in text
    return "REPORT-09" if listed and withheld else NONE


@fires("REPORT-09", via="function")
def report_09_absence_with_a_note_is_listed_without_it() -> str:
    return _reasons_decision(NOTE)


@quiet("REPORT-09", via="function")
def report_09_absence_with_no_note() -> str:
    return _reasons_decision(None)
