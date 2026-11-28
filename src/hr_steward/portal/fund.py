"""The Fund page (decision 31): limit tiles, the employee's fund requests with their status
chips, and the ledger with the balance after each entry and a link to its request."""

from typing import Any

from hr_steward.portal.requests import list_requests, trace_href
from hr_steward.portal.viewer import Viewer, scoped
from hr_steward.portal.workspace import Workspace, rows

COURSE_CAP = 120


def _usd(cents: int | None) -> float | None:
    return None if cents is None else round(cents / 100, 2)


def fund_page(ws: Workspace, viewer: Viewer, employee: str | None = None) -> dict[str, Any]:
    employee = scoped(viewer, employee)
    fund = ws.rules().data.fund
    where, args = ("WHERE employee_id = ?", (employee,)) if employee else ("", ())
    with ws.hr() as conn:
        balance = rows(
            conn,
            "SELECT limit_cents, spent_cents FROM fund_balances "
            "WHERE employee_id = ? AND fund_year = ?",
            employee,
            ws.today().year,
        )
        ledger = rows(
            conn,
            "SELECT ledger_id, employee_id, amount_cents, currency, course, approved_at, "
            f"request_id, balance_after_cents FROM fund_ledger {where} "
            "ORDER BY approved_at, ledger_id",
            *args,
        )
    limit = balance[0]["limit_cents"] if balance else None
    spent = balance[0]["spent_cents"] if balance else None
    return {
        "employee_id": employee,
        "tiles": {
            "yearly_limit_usd": fund.yearly_limit,
            "cap_per_request_usd": fund.cap_per_request,
            "currency": fund.currency,
            "remaining_usd": _usd(limit - spent) if balance else None,
            "spent_usd": _usd(spent),
        },
        "requests": list_requests(ws, viewer, employee=employee, type="fund_request"),
        "ledger": [
            {
                "ledger_id": e["ledger_id"],
                "employee_id": e["employee_id"],
                "amount_usd": _usd(e["amount_cents"]),
                "currency": e["currency"],
                "course": e["course"][:COURSE_CAP],
                "balance_after_usd": _usd(e["balance_after_cents"]),
                "approved_at": e["approved_at"],
                "request_id": e["request_id"],
                "trace": {"href": trace_href(e["request_id"])} if e["request_id"] else None,
            }
            for e in ledger
        ],
    }
