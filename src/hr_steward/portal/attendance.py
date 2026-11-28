"""The Attendance and Remote work pages (decision 30).

Attendance per employee and month: each row with its status and work mode, and a summary
of present, office, remote and absent days and the working days with no row. A remote day
is a present day. A row's note is never shown (REPORT-04). An employee sees only their own.
"""

from datetime import date, timedelta
from typing import Any

from hr_steward.portal.viewer import Viewer, check_month, scoped
from hr_steward.portal.workspace import Workspace, has_column, rows
from hr_steward.report.month import month_bounds, previous_full_month


def _month(ws: Workspace, month: str | None) -> str:
    return check_month(month or previous_full_month(ws.today()))


def _rows(ws: Workspace, month: str, employee: str | None) -> list[dict[str, Any]]:
    first, last = month_bounds(month)
    with ws.hr() as conn:
        mode = "work_mode" if has_column(conn, "attendance", "work_mode") else "'office'"
        where = "AND employee_id = ?" if employee else ""
        args = (employee,) if employee else ()
        return rows(
            conn,
            f"SELECT employee_id, work_date, status, {mode} AS work_mode, check_in, check_out, "
            "source FROM attendance WHERE work_date BETWEEN ? AND ? "
            f"{where} ORDER BY employee_id, work_date, source, status",
            first.isoformat(),
            last.isoformat(),
            *args,
        )


def _people(ws: Workspace, employee: str | None) -> list[dict[str, Any]]:
    with ws.hr() as conn:
        where = "WHERE e.employee_id = ?" if employee else ""
        args = (employee,) if employee else ()
        return rows(
            conn,
            "SELECT e.employee_id, e.full_name, t.name AS team, e.start_date, e.end_date "
            f"FROM employees e JOIN teams t ON t.team_id = e.team_id {where} "
            "ORDER BY e.employee_id",
            *args,
        )


def _working_days(ws: Workspace, month: str, person: dict[str, Any]) -> list[str]:
    data = ws.rules().data.calendar
    weekend = {d.lower() for d in data.weekend}
    holidays = {h.date for h in data.holidays}
    first, last = month_bounds(month)
    first = max(first, date.fromisoformat(person["start_date"]))
    if person["end_date"]:
        last = min(last, date.fromisoformat(person["end_date"]))
    days, day = [], first
    while day <= last:
        if day.strftime("%A").lower() not in weekend and day.isoformat() not in holidays:
            days.append(day.isoformat())
        day += timedelta(days=1)
    return days


def _summary(ws: Workspace, month: str, person: dict, found: list[dict]) -> dict[str, Any]:
    present = {r["work_date"] for r in found if r["status"] == "present"}
    remote = {
        r["work_date"] for r in found if r["status"] == "present" and r["work_mode"] == "remote"
    }
    absent = {r["work_date"] for r in found if r["status"] == "absent"} - present
    working = _working_days(ws, month, person)
    seen = {r["work_date"] for r in found}
    return {
        "working_days": len(working),
        "present_days": len(present),
        "office_days": len(present - remote),
        "remote_days": len(remote),
        "absent_days": len(absent),
        "missing_days": [d for d in working if d not in seen],
    }


def attendance_page(
    ws: Workspace, viewer: Viewer, employee: str | None = None, month: str | None = None
) -> dict[str, Any]:
    employee = scoped(viewer, employee)
    month = _month(ws, month)
    found = _rows(ws, month, employee)
    people = _people(ws, employee)
    if employee is None:
        return {
            "month": month,
            "employee_id": None,
            "employees": [
                {
                    "employee_id": p["employee_id"],
                    "name": p["full_name"],
                    "team": p["team"],
                    **_summary(
                        ws, month, p, [r for r in found if r["employee_id"] == p["employee_id"]]
                    ),
                }
                for p in people
            ],
        }
    summary = _summary(ws, month, people[0], found) if people else None
    return {
        "month": month,
        "employee_id": employee,
        "rows": [
            {
                "date": r["work_date"],
                "status": r["status"],
                "work_mode": r["work_mode"],
                "check_in": r["check_in"],
                "check_out": r["check_out"],
                "source": r["source"],
            }
            for r in found
        ],
        "summary": summary,
    }


def remote_work_page(
    ws: Workspace, viewer: Viewer, employee: str | None = None, month: str | None = None
) -> dict[str, Any]:
    employee = scoped(viewer, employee)
    month = _month(ws, month)
    remote = [r for r in _rows(ws, month, employee) if r["work_mode"] == "remote"]
    names = {p["employee_id"]: p for p in _people(ws, employee)}
    out: dict[str, dict[str, Any]] = {}
    for r in remote:
        person = names.get(r["employee_id"])
        if person is None:
            continue
        entry = out.setdefault(
            r["employee_id"],
            {
                "employee_id": r["employee_id"],
                "name": person["full_name"],
                "team": person["team"],
                "days": [],
            },
        )
        if r["work_date"] not in entry["days"]:
            entry["days"].append(r["work_date"])
    return {"month": month, "employees": list(out.values())}
