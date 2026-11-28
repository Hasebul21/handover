"""Who is looking (decision 30, scoping). The server decides what a page shows.

The viewer is the employee the server's "Act as" value names, never a field the browser
sends. An HR user sees everyone. An employee sees only their own requests, leave and
attendance. The HR list comes from the rules file (decision 3).
"""

from dataclasses import dataclass

from hr_steward.portal.workspace import Workspace, rows


class Forbidden(Exception):
    """The viewer may not see what was asked for."""


class NotFound(Exception):
    """There is no such item, or the viewer may not know that it exists."""


class BadQuery(ValueError):
    """A filter or a month that is not valid."""


def check_month(month: str) -> str:
    import re

    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise BadQuery("write the month as YYYY-MM, such as 2026-11")
    return month


@dataclass(frozen=True)
class Viewer:
    employee_id: str
    is_hr: bool
    label: str | None = None

    def can_see(self, employee_id: str | None) -> bool:
        return self.is_hr or (employee_id is not None and employee_id == self.employee_id)

    def require_hr(self) -> None:
        if not self.is_hr:
            raise Forbidden("this page is for HR users")


def viewer_for(ws: Workspace, employee_id: str) -> Viewer:
    """The viewer for an employee ID. NotFound when no such employee is on record."""
    with ws.hr() as conn:
        found = rows(conn, "SELECT 1 FROM employees WHERE employee_id = ?", employee_id)
    if not found:
        raise NotFound(f"no employee {employee_id}")
    labels = {u.employee_id: u.label for u in ws.rules().data.hr_users.users}
    return Viewer(employee_id, employee_id in labels, labels.get(employee_id))


def scoped(viewer: Viewer, employee: str | None) -> str | None:
    """The employee a page shows. An employee always sees themselves and may not ask for
    anyone else. An HR user sees the employee asked for, or everyone (None)."""
    if viewer.is_hr:
        return employee
    if employee is not None and employee != viewer.employee_id:
        raise Forbidden("an employee sees only their own data")
    return viewer.employee_id


def person_labels(ws: Workspace) -> dict[str, str]:
    """The label of each person a case can go to: HR X, HR Y, HR Z and the CEO."""
    data = ws.rules().data
    labels = {u.employee_id: u.label for u in data.hr_users.users}
    for member in data.approvers.pool:
        labels.setdefault(member.employee_id, member.role.replace("_", " ").upper())
    return labels


def assignees(ws: Workspace, ids: list[str] | str | None) -> list[dict[str, str | None]]:
    if isinstance(ids, str):
        ids = [i for i in ids.split(",") if i]
    labels = person_labels(ws)
    return [{"employee_id": i, "label": labels.get(i)} for i in ids or []]
