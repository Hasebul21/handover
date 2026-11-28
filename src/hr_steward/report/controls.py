"""Control totals for the monthly report (REPORT-05).

Code counts the approved leave days three ways: by leave type, by adding up the employee
rows, and in the summary. All three must give the same number. Each employee's working days
must also equal their present, approved leave, unapproved absence and data gap days. Any
difference is named in `problems`, and a report whose totals do not reconcile is never
written or sent.

The source queries are listed with their ID, the call ID of that read in the run's trace,
and the rows each one returned, so a reader can find every figure's source.
"""

from collections import Counter
from typing import Any

WORKING_CLASSES = ("present", "approved_leave", "unapproved_absence", "data_gap")


def control_totals(report: dict[str, Any]) -> dict[str, Any]:
    problems: list[str] = []
    by_type: Counter[str] = Counter()
    for person in report["employees"]:
        who = person["employee_id"]
        types = person.get("leave_by_type") or {}
        if sum(types.values()) != person["approved_leave"]:
            problems.append(
                f"{who}: leave days by type add up to {sum(types.values())}, "
                f"the employee row says {person['approved_leave']}"
            )
        parts = sum(person[k] for k in WORKING_CLASSES)
        if parts != person["working_days"]:
            problems.append(
                f"{who}: present, leave, absence and gap days add up to {parts}, "
                f"working days are {person['working_days']}"
            )
        by_type.update(types)
    totals = report["totals"]
    leave_days = {
        "by_type": sum(by_type.values()),
        "employee_rows": sum(p["approved_leave"] for p in report["employees"]),
        "summary": totals["approved_leave"],
    }
    if len(set(leave_days.values())) != 1:
        problems.append(
            f"approved leave days: {leave_days['by_type']} by type, "
            f"{leave_days['employee_rows']} in the employee rows, "
            f"{leave_days['summary']} in the summary"
        )
    working = sum(totals[k] for k in WORKING_CLASSES)
    if working != totals["working_days"]:
        problems.append(
            f"the summary's day classes add up to {working}, "
            f"its working days are {totals['working_days']}"
        )
    queries = report.get("queries") or []
    return {
        "leave_by_type": dict(sorted(by_type.items())),
        "leave_days": leave_days,
        "queries": len(queries),
        "rows": sum(q["rows"] for q in queries if q.get("rows") is not None),
        "reconciles": not problems,
        "problems": problems,
    }
