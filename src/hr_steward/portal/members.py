"""The Members page (decision 31): the directory with search and a team filter, and a
profile with the fields and the change history.

The directory shows name, team, role and official email, with the mobile number masked to
its last 2 digits (PRIV-01). Everyone may read the directory. A profile is for the
employee and HR users. History values are masked; a held field shows a Held badge with
the generic reason only.
"""

from datetime import datetime
from typing import Any

from hr_steward.portal.mask import mask_field, mask_mobile, mask_name
from hr_steward.portal.requests import trace_href
from hr_steward.portal.viewer import Forbidden, NotFound, Viewer
from hr_steward.portal.workspace import Workspace, rows

MEMBER_SQL = (
    "SELECT e.employee_id, e.full_name, e.team_id, t.name AS team, e.job_role, "
    "e.official_email, e.mobile_number, e.start_date, e.end_date FROM employees e "
    "JOIN teams t ON t.team_id = e.team_id"
)
PROFILE_SQL = (
    "SELECT e.employee_id, e.full_name, e.team_id, t.name AS team, e.job_role, "
    "e.official_email, e.mobile_number, e.start_date, e.end_date, e.address, "
    "e.emergency_contact_name, e.emergency_contact_mobile_number FROM employees e "
    "JOIN teams t ON t.team_id = e.team_id WHERE e.employee_id = ?"
)


def _member(ws: Workspace, e: dict[str, Any]) -> dict[str, Any]:
    departed = e["end_date"] is not None and e["end_date"] < ws.today().isoformat()
    return {
        "employee_id": e["employee_id"],
        "name": e["full_name"],
        "team_id": e["team_id"],
        "team": e["team"],
        "role": e["job_role"],
        "official_email": e["official_email"],
        "mobile_masked": mask_mobile(e["mobile_number"]),
        "status": "departed" if departed else "active",
    }


def directory(
    ws: Workspace, viewer: Viewer, q: str | None = None, team: str | None = None
) -> dict[str, Any]:
    with ws.hr() as conn:
        found = rows(conn, f"{MEMBER_SQL} ORDER BY e.employee_id")
        teams = rows(conn, "SELECT team_id, name FROM teams ORDER BY team_id")
    members = [_member(ws, e) for e in found]
    if team:
        members = [m for m in members if team.lower() in (m["team_id"].lower(), m["team"].lower())]
    if q:
        needle = q.strip().lower()
        members = [
            m
            for m in members
            if needle in m["employee_id"].lower()
            or needle in m["name"].lower()
            or needle in m["official_email"].lower()
        ]
    return {"members": members, "teams": teams}


def profile(ws: Workspace, viewer: Viewer, employee_id: str) -> dict[str, Any]:
    if not viewer.can_see(employee_id):
        raise Forbidden("an employee sees only their own profile")
    with ws.hr() as conn:
        found = rows(conn, PROFILE_SQL, employee_id)
        changes = rows(
            conn,
            "SELECT field_name, old_value, new_value, request_id, changed_at FROM field_history "
            "WHERE employee_id = ? ORDER BY changed_at, history_id",
            employee_id,
        )
    if not found:
        raise NotFound(f"no employee {employee_id}")
    e = found[0]
    with ws.state() as conn:
        holds = rows(
            conn,
            "SELECT request_id, field_name, reason, ts FROM field_holds WHERE employee_id = ?",
            employee_id,
        )
    history = [
        {
            "field": c["field_name"],
            "old": mask_field(c["field_name"], c["old_value"]),
            "new": mask_field(c["field_name"], c["new_value"]),
            "ts": c["changed_at"],
            "request_id": c["request_id"],
            "held": False,
            "reason": None,
            "trace": {"href": trace_href(c["request_id"])} if c["request_id"] else None,
        }
        for c in changes
    ] + [
        {
            "field": h["field_name"],
            "old": None,
            "new": None,
            "ts": h["ts"],
            "request_id": h["request_id"],
            "held": True,
            "reason": h["reason"],
            "trace": {"href": trace_href(h["request_id"])},
        }
        for h in holds
    ]
    history.sort(key=lambda h: _moment(h["ts"]))
    return {
        **_member(ws, e),
        "fields": {
            "name": e["full_name"],
            "mobile_number": mask_mobile(e["mobile_number"]),
            "address": mask_field("address", e["address"]),
            "emergency_contact_name": mask_name(e["emergency_contact_name"]),
            "emergency_contact_mobile_number": mask_mobile(e["emergency_contact_mobile_number"]),
            "start_date": e["start_date"],
            "end_date": e["end_date"],
        },
        "history": history,
    }


def _moment(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))
