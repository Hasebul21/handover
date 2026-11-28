"""The Leave page (decision 31): balance tiles, a month calendar with approved leave,
holidays and weekends, and each application with the working days code counted and its
status. An application In discussion carries its case card with the options."""

import json
from datetime import timedelta
from typing import Any

from hr_steward.agent.status import LABELS
from hr_steward.portal.cases import case_card
from hr_steward.portal.requests import CHIPS, all_visible
from hr_steward.portal.viewer import Viewer, check_month, scoped
from hr_steward.portal.workspace import Workspace, rows
from hr_steward.report.month import month_bounds

RECORD_STATUS = {"approved": "approved", "pending": "in_progress", "rejected": "rejected"}


def leave_page(
    ws: Workspace, viewer: Viewer, employee: str | None = None, month: str | None = None
) -> dict[str, Any]:
    employee = scoped(viewer, employee)
    month = check_month(month or ws.today().strftime("%Y-%m"))
    where, args = ("WHERE employee_id = ?", (employee,)) if employee else ("", ())
    with ws.hr() as conn:
        balances = rows(
            conn,
            "SELECT employee_id, leave_type_id, remaining_days FROM leave_balances "
            f"{where} {'AND' if where else 'WHERE'} leave_year = ? "
            "ORDER BY employee_id, leave_type_id",
            *args,
            ws.today().year,
        )
        records = rows(
            conn,
            "SELECT leave_id, employee_id, leave_type_id, start_date, end_date, working_days, "
            f"status, request_id, counted_days FROM leave_records {where} "
            "ORDER BY start_date, leave_id",
            *args,
        )
        holidays = {
            r["holiday_date"]: r["name"]
            for r in rows(conn, "SELECT holiday_date, name FROM company_holidays")
        }
    tiles: dict[str, dict[str, int]] = {}
    for b in balances:
        tiles.setdefault(b["employee_id"], {})[b["leave_type_id"]] = b["remaining_days"]
    return {
        "employee_id": employee,
        "month": month,
        "balances": tiles,
        "calendar": _calendar(ws, month, records, holidays),
        "applications": _applications(ws, viewer, employee, records),
    }


def _calendar(
    ws: Workspace, month: str, records: list[dict[str, Any]], holidays: dict[str, str]
) -> dict[str, Any]:
    weekend = {d.lower() for d in ws.rules().data.calendar.weekend}
    on_leave: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        if r["status"] != "approved":
            continue
        for day in json.loads(r["counted_days"] or "[]"):
            on_leave.setdefault(day, []).append(
                {
                    "employee_id": r["employee_id"],
                    "leave_type": r["leave_type_id"],
                    "leave_id": r["leave_id"],
                    "request_id": r["request_id"],
                }
            )
    first, last = month_bounds(month)
    days = []
    day = first
    while day <= last:
        key = day.isoformat()
        days.append(
            {
                "date": key,
                "weekday": day.strftime("%a"),
                "weekend": day.strftime("%A").lower() in weekend,
                "holiday": holidays.get(key),
                "leave": on_leave.get(key, []),
            }
        )
        day += timedelta(days=1)
    return {"month": month, "days": days}


def _view(status: str) -> dict[str, str]:
    return {"status": status, "status_label": LABELS[status], "chip": CHIPS[status]}


def _applications(
    ws: Workspace, viewer: Viewer, employee: str | None, records: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    requests = {
        info.request_id: (info, row)
        for info, row in all_visible(ws, viewer)
        if row["route"] == "leave_request" and (employee is None or employee in info.owners)
    }
    out = []
    for r in records:
        pair = requests.pop(r["request_id"], None) if r["request_id"] else None
        status = pair[1]["status"] if pair else RECORD_STATUS[r["status"]]
        out.append(
            {
                "leave_id": r["leave_id"],
                "request_id": r["request_id"],
                "employee_id": r["employee_id"],
                "leave_type": r["leave_type_id"],
                "start_date": r["start_date"],
                "end_date": r["end_date"],
                "working_days": r["working_days"],
                "counted_days": json.loads(r["counted_days"] or "[]"),
                **_view(status),
                "rule_id": pair[1]["rule_id"] if pair else None,
                "case": None,
                "trace": pair[1]["trace"] if pair else None,
            }
        )
    for info, row in requests.values():
        end = info.end or {}
        out.append(
            {
                "leave_id": None,
                "request_id": info.request_id,
                "employee_id": row["employee_id"],
                "leave_type": end.get("leave_type"),
                "start_date": end.get("start_date"),
                "end_date": end.get("end_date"),
                "working_days": end.get("working_days"),
                "counted_days": list(end.get("counted_days") or []),
                **_view(row["status"]),
                "rule_id": row["rule_id"],
                "case": case_card(ws, row["case_id"]) if row["case_id"] else None,
                "trace": row["trace"],
            }
        )
    return out
