"""Freshness (decision 30): the status events written since a given event number, so a page
can update when the agent finishes. The event number is the row number of the event in
`request_status_events`, which only grows. An employee gets only their own requests'
events, but `last` moves past every event, so a poll never asks for the same rows again."""

from typing import Any

from hr_steward.portal.requests import event_view, index, visible
from hr_steward.portal.viewer import Viewer
from hr_steward.portal.workspace import Workspace, rows


def events_since(ws: Workspace, viewer: Viewer, after: int = 0) -> dict[str, Any]:
    with ws.state() as conn:
        found = rows(
            conn,
            "SELECT rowid AS number, request_id, seq, status, label, rule_id, case_id, "
            "assigned_to, ts FROM request_status_events WHERE rowid > ? ORDER BY rowid",
            after,
        )
    if not found:
        return {"events": [], "last": after}
    requests = index(ws)
    events = []
    for event in found:
        info = requests.get(event["request_id"])
        if info is None or not visible(viewer, info):
            if not viewer.is_hr:
                continue
        events.append(
            {
                **event_view(event),
                "request_id": event["request_id"],
                "employee_id": info.employee_id if info else None,
                "route": info.route_label if info else None,
            }
        )
    return {"events": events, "last": found[-1]["number"]}


def last_event(ws: Workspace) -> int:
    """The newest event number, or 0 before the first event."""
    with ws.state() as conn:
        found = rows(conn, "SELECT max(rowid) AS last FROM request_status_events")
    return int(found[0]["last"] or 0) if found else 0
