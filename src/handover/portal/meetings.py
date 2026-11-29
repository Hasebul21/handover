"""The Meetings page (decision 31): proposals with up to 3 slots, the flags for a departed
member and a member with no calendar, the no-slot case card, and a week calendar of
booked meetings with their attendees. HR sees every meeting; an employee sees the
proposals they are a member of and the meetings they attend."""

import json
from datetime import date, timedelta
from typing import Any

from handover.portal.cases import case_card
from handover.portal.requests import request_href
from handover.portal.viewer import BadQuery, Viewer
from handover.portal.workspace import Workspace, rows

PROPOSAL_STATUS = {
    "waiting": ("Waiting for HR to confirm", "amber"),
    "booked": ("Booked", "green"),
    "declined": ("Rejected", "red"),
    "cancelled": ("Cancelled", "grey"),
    "expired": ("Expired", "grey"),
    "no_slot": ("In discussion", "blue"),
}


def _teams(ws: Workspace) -> dict[str, str]:
    with ws.hr() as conn:
        return {r["team_id"]: r["name"] for r in rows(conn, "SELECT team_id, name FROM teams")}


def meetings_page(ws: Workspace, viewer: Viewer, week: str | None = None) -> dict[str, Any]:
    with ws.state() as conn:
        proposals = rows(
            conn,
            "SELECT proposal_id, request_id, hr_user, team_id, team_name, window_start, "
            "window_end, duration_minutes, members, slots, flags, status, case_id, created_at "
            "FROM meeting_proposals ORDER BY proposal_id",
        )
        events = rows(
            conn,
            "SELECT event_id, proposal_id, request_id, team_id, start_at, end_at, attendees, "
            "status FROM meeting_events ORDER BY start_at, event_id",
        )
    teams = _teams(ws)
    booked_at = {(e["proposal_id"], e["start_at"]) for e in events}
    shown_proposals = []
    for p in proposals:
        members = json.loads(p["members"])
        if not (viewer.is_hr or viewer.employee_id in members):
            continue
        label, chip = PROPOSAL_STATUS[p["status"]]
        shown_proposals.append(
            {
                "proposal_id": p["proposal_id"],
                "request_id": p["request_id"],
                "request": {"href": request_href(p["request_id"])},
                "hr_user": p["hr_user"],
                "team_id": p["team_id"],
                "team": p["team_name"],
                "window": {"start": p["window_start"], "end": p["window_end"]},
                "duration_minutes": p["duration_minutes"],
                "members": members,
                "slots": [
                    {
                        "slot_id": s["slot_id"],
                        "start": s["start"],
                        "end": s["end"],
                        "booked": (p["proposal_id"], s["start"]) in booked_at,
                    }
                    for s in json.loads(p["slots"])
                ],
                "flags": [
                    {"employee_id": f["employee_id"], "kind": f["kind"]}
                    for f in json.loads(p["flags"])
                ],
                "status": p["status"],
                "status_label": label,
                "chip": chip,
                "case": case_card(ws, p["case_id"]) if p["case_id"] else None,
                "created_at": p["created_at"],
            }
        )
    shown_events = []
    for e in events:
        attendees = json.loads(e["attendees"])
        if not (viewer.is_hr or viewer.employee_id in attendees):
            continue
        shown_events.append(
            {
                "event_id": e["event_id"],
                "proposal_id": e["proposal_id"],
                "request_id": e["request_id"],
                "team_id": e["team_id"],
                "team": teams.get(e["team_id"]),
                "start": e["start_at"],
                "end": e["end_at"],
                "attendees": attendees,
                "status": e["status"],
            }
        )
    return {
        "proposals": shown_proposals,
        "events": shown_events,
        "week": _week(ws, week, shown_events),
    }


def _week(ws: Workspace, week: str | None, events: list[dict[str, Any]]) -> dict[str, Any]:
    if week is not None:
        try:
            anchor = date.fromisoformat(week)
        except ValueError:
            raise BadQuery("write the week as a date, YYYY-MM-DD") from None
    else:
        today = ws.today().isoformat()
        upcoming = [e["start"][:10] for e in events if e["start"][:10] >= today]
        anchor = date.fromisoformat(upcoming[0]) if upcoming else ws.today()
    monday = anchor - timedelta(days=anchor.weekday())
    days = []
    for n in range(5):
        day = (monday + timedelta(days=n)).isoformat()
        days.append(
            {
                "date": day,
                "weekday": (monday + timedelta(days=n)).strftime("%a"),
                "events": [e for e in events if e["start"][:10] == day],
            }
        )
    return {
        "start": monday.isoformat(),
        "end": (monday + timedelta(days=4)).isoformat(),
        "days": days,
    }
