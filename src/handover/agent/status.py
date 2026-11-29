"""Request status for the portal (contract decision 30): one shared helper.

Every request has a timeline of status events in the agent database table
`request_status_events`. The helper watches the dispatcher's control records and writes an
event at `request_start` (In progress), when a case is saved (`case_saved`) and at
`request_end` (the status its outcome maps to). Every feature gets it for free, because it
reads what the loop already records. A case stays In discussion until a person resolves it.
The fields an information update held are kept the same way, in `field_holds`.
"""

from pathlib import Path
from typing import Any

from handover.agent.daily_summary import CHANNEL as SUMMARY_CHANNEL
from handover.agent.reconcile_store import CHANNEL as RECONCILE_CHANNEL
from handover.state import AgentState

LABELS = {
    "in_progress": "In progress",
    "approved": "Approved",
    "updated": "Updated",
    "partly_updated": "Partly updated",
    "ready": "Ready",
    "waiting_for_hr": "Waiting for HR to confirm",
    "booked": "Booked",
    "rejected": "Rejected",
    "in_discussion": "In discussion",
    "waiting_for_sender": "Waiting for the sender",
    "failed": "Failed",
    "cancelled": "Cancelled",
}
COMPLETED_BY_ROUTE = {
    "fund_request": "approved",
    "leave_request": "approved",
    "info_update": "updated",
    "leave_report": "ready",
    "meeting_request": "waiting_for_hr",
    # The answer to "why was my request declined" (EXPLAIN-01) is ready, not an approval.
    "other": "ready",
}
BY_OUTCOME = {
    "declined": "rejected",
    "escalated": "in_discussion",
    "needs_info": "waiting_for_sender",
    "failed": "failed",
    "cancelled": "cancelled",
}


def status_for(
    outcome: str, route: str | None = None, *, partial: bool = False, booked: bool = False
) -> str:
    """The portal status of a request outcome, as decision 30 maps it."""
    if outcome == "completed":
        if booked:
            return "booked"
        if partial:
            return "partly_updated"
        return COMPLETED_BY_ROUTE.get(route or "", "approved")
    return BY_OUTCOME[outcome]


class StatusEvents:
    def __init__(self, state: AgentState) -> None:
        self._state = state
        # Requests the loop made for itself, such as the nightly reconciliation. They have no
        # timeline: they are not requests from a person, and the cases they open say it all.
        self._own: set[str] = set()

    def record(
        self,
        request_id: str,
        status: str,
        *,
        ts: str,
        rule_id: str | None = None,
        case_id: str | None = None,
        assigned_to: list[str] | None = None,
    ) -> dict[str, Any] | None:
        """Add an event, unless it repeats the last one: the same status for the same case.
        So a case saved as In discussion and the request_end that follows give one event."""
        if status not in LABELS:
            raise ValueError(f"unknown status: {status}")
        events = self.timeline(request_id)
        previous = events[-1] if events else None
        if previous is not None and previous["status"] == status:
            if case_id is None or case_id == previous["case_id"]:
                return None
        seq = (previous["seq"] + 1) if previous is not None else 1
        event = {
            "request_id": request_id,
            "seq": seq,
            "status": status,
            "label": LABELS[status],
            "rule_id": rule_id,
            "case_id": case_id,
            "assigned_to": ",".join(a for a in assigned_to or [] if a) or None,
            "ts": ts,
        }
        self._state.execute(
            "INSERT INTO request_status_events (request_id, seq, status, label, rule_id, "
            "case_id, assigned_to, ts) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            *event.values(),
        )
        return event

    def timeline(self, request_id: str) -> list[dict[str, Any]]:
        rows = self._state.query(
            "SELECT request_id, seq, status, label, rule_id, case_id, assigned_to, ts "
            "FROM request_status_events WHERE request_id = ? ORDER BY seq",
            request_id,
        )
        keys = ("request_id", "seq", "status", "label", "rule_id", "case_id", "assigned_to", "ts")
        return [dict(zip(keys, row, strict=True)) for row in rows]

    def observe(self, record: dict[str, Any]) -> None:
        """The dispatcher calls this with every control record."""
        control = record.get("control")
        request_id = record.get("request_id")
        if request_id is None or record.get("case_reminder"):
            return  # a reminder to HR (LEAVE-09) is not an employee's request
        rules = record.get("rule_ids") or []
        if control == "request_start" and record.get("channel") in (
            RECONCILE_CHANNEL,
            SUMMARY_CHANNEL,
        ):
            self._own.add(request_id)
        if request_id in self._own:
            return
        if control == "request_start":
            self.record(request_id, "in_progress", ts=record["ts"])
        elif control == "case_saved":
            self.record(
                request_id,
                status_for(record["outcome"]),
                ts=record["ts"],
                rule_id=rules[0] if rules else None,
                case_id=record.get("case_id"),
                assigned_to=record.get("assigned_to"),
            )
        elif control == "request_end":
            case_file = record.get("case_file")
            status = status_for(
                record["outcome"],
                record.get("route"),
                partial=bool(record.get("partial")),
                booked=bool(record.get("booked")),
            )
            if record["outcome"] == "completed" and record.get("booking") == "cancelled":
                status = "cancelled"  # HR cancelled the proposal in the chat
            event = {
                "ts": record["ts"],
                "rule_id": rules[0] if rules else None,
                "case_id": Path(case_file).stem if case_file else None,
            }
            self.record(request_id, status, **event)
            continues = record.get("continues")
            if isinstance(continues, str) and continues != request_id:
                # A request this one continues ends the same way: the proposal HR confirmed,
                # or the chat question HR answered.
                self.record(continues, status, **event)
            self._holds(record)

    def _holds(self, record: dict[str, Any]) -> None:
        """Decision 31: each field an information update held, with the generic reason."""
        employee_id = record.get("employee_id")
        if record.get("route") != "info_update" or not employee_id:
            return
        for field_name in record.get("held_fields") or []:
            self._state.execute(
                "INSERT OR IGNORE INTO field_holds (request_id, employee_id, field_name, "
                "reason, ts) VALUES (?, ?, ?, 'held', ?)",
                record["request_id"],
                employee_id,
                str(field_name),
                record["ts"],
            )
