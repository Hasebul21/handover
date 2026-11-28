"""The meeting tables (decision 31, MEET-07) and the chat follow-ups, in the agent database.

A proposal is saved for the Meetings page with its slots, flags and status. A waiting
proposal also gets a pending approval: the booking happens only when HR confirms one of its
slots in the chat. A confirm is bound to the proposal, the slot, the chat session and the
HR user who asked. It is claimed once, by one booking request, and it expires. A booking
request that crashes after its claim gets the same claim back when it resumes.

Approval binding: each slot is one action, and its SHA-256 digest (tool, arguments,
employee, request ID) is saved with the approval. A confirm whose slot no longer gives its
saved digest is refused, and so is a confirm from the employee the action is for when
someone else asked, or from the request that made the proposal.

A chat follow-up keeps a request that ended `needs_info`, so HR's next message in the same
session is merged into it instead of starting over. One follow-up is open per session; a
newer one replaces it, and it expires after a fixed time.

Rows hold IDs, team names, times and statuses only (PRIV-01).
"""

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from hr_steward.agent.approvals import booking_digest
from hr_steward.state import AgentState

PROPOSAL_STATUSES = ("waiting", "booked", "declined", "cancelled", "expired", "no_slot")
APPROVAL_FOR = {
    "booked": "confirmed",
    "declined": "declined",
    "cancelled": "cancelled",
    "expired": "expired",
}
PROPOSAL_COLUMNS = (
    "proposal_id",
    "request_id",
    "run_id",
    "session_id",
    "hr_user",
    "team_id",
    "team_name",
    "window_start",
    "window_end",
    "duration_minutes",
    "members",
    "slots",
    "flags",
    "status",
    "case_id",
    "created_at",
    "updated_at",
)
EVENT_COLUMNS = (
    "event_id",
    "proposal_id",
    "request_id",
    "team_id",
    "start_at",
    "end_at",
    "attendees",
    "status",
    "created_at",
)
APPROVAL_COLUMNS = (
    "approval_id",
    "request_id",
    "kind",
    "requested_by",
    "session_id",
    "payload",
    "status",
    "created_at",
    "expires_at",
    "decided_at",
    "decided_by_request",
    "on_behalf_of",
    "action_digests",
    "approved_digest",
)
FOLLOWUP_COLUMNS = (
    "request_id",
    "session_id",
    "hr_user",
    "route",
    "fields",
    "need",
    "status",
    "created_at",
    "expires_at",
    "closed_at",
    "closed_by",
)


@dataclass(frozen=True)
class ApprovalClaim:
    """`ok`, `unknown` (no such proposal), `unknown_slot`, `self_approval` (the employee
    the action is for, or the request that proposed it), `not_bound` (another session or
    HR user), `not_pending` (already used, declined or cancelled), `expired` or `changed`
    (the slot no longer gives the digest saved with the approval). `digest` is the digest
    an `ok` claim approved."""

    kind: str
    proposal: dict[str, Any] | None = None
    slot: dict[str, Any] | None = None
    digest: str | None = None


def attendees_of(members: list[str], flags: list[dict[str, Any]]) -> list[str]:
    """The members a booking invites: every member not flagged, in the proposal's order."""
    flagged = {f["employee_id"] for f in flags}
    return [m for m in members if m not in flagged]


def _iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("a meeting time must carry its time zone")
    return moment.isoformat(timespec="seconds")


class MeetingStore:
    def __init__(self, state: AgentState) -> None:
        self._state = state

    # --- proposals and approvals ---

    def save_proposal(
        self,
        *,
        proposal_id: str,
        request_id: str,
        run_id: str,
        session_id: str | None,
        hr_user: str,
        team_id: str,
        team_name: str,
        window_start: str,
        window_end: str,
        duration_minutes: int,
        members: list[str],
        slots: list[dict[str, Any]],
        flags: list[dict[str, Any]],
        status: str,
        created_at: datetime,
        expires_at: datetime,
        case_id: str | None = None,
        on_behalf_of: str | None = None,
    ) -> None:
        """Save a proposal once. A resumed request that saves it again changes nothing.

        `on_behalf_of` is the employee the booking is for: the HR user who asked, unless the
        request names someone else."""
        if status not in ("waiting", "no_slot"):
            raise ValueError("a new proposal is waiting or has no slot")
        when = _iso(created_at)
        self._state.execute(
            f"INSERT OR IGNORE INTO meeting_proposals ({', '.join(PROPOSAL_COLUMNS)}) "
            f"VALUES ({', '.join('?' * len(PROPOSAL_COLUMNS))})",
            proposal_id,
            request_id,
            run_id,
            session_id,
            hr_user,
            team_id,
            team_name,
            window_start,
            window_end,
            duration_minutes,
            json.dumps(members),
            json.dumps(slots),
            json.dumps(flags),
            status,
            case_id,
            when,
            when,
        )
        if status != "waiting":
            return
        payload = {"team_id": team_id, "members": members, "slots": slots}
        subject = on_behalf_of or hr_user
        digests = self.slot_digests(proposal_id, request_id, subject, members, flags, slots)
        self._state.execute(
            f"INSERT OR IGNORE INTO pending_approvals ({', '.join(APPROVAL_COLUMNS)}) "
            f"VALUES ({', '.join('?' * len(APPROVAL_COLUMNS))})",
            proposal_id,
            request_id,
            "meeting_booking",
            hr_user,
            session_id or "",
            json.dumps(payload, sort_keys=True),
            "pending",
            when,
            _iso(expires_at),
            None,
            None,
            subject,
            json.dumps(digests, sort_keys=True),
            None,
        )

    @staticmethod
    def slot_digests(
        proposal_id: str,
        request_id: str,
        subject: str,
        members: list[str],
        flags: list[dict[str, Any]],
        slots: list[dict[str, Any]],
    ) -> dict[str, str]:
        """The digest of the booking each slot stands for."""
        attendees = attendees_of(members, flags)
        return {
            str(s["slot_id"]): booking_digest(
                proposal_id, s, attendees, employee_id=subject, request_id=request_id
            )
            for s in slots
        }

    def proposal(self, proposal_id: str) -> dict[str, Any] | None:
        rows = self._state.query(
            f"SELECT {', '.join(PROPOSAL_COLUMNS)} FROM meeting_proposals WHERE proposal_id = ?",
            proposal_id,
        )
        return self._proposal_row(rows[0]) if rows else None

    def proposal_for_request(self, request_id: str) -> dict[str, Any] | None:
        """The proposal this request saved, so a resumed request reuses its ID."""
        rows = self._state.query(
            f"SELECT {', '.join(PROPOSAL_COLUMNS)} FROM meeting_proposals WHERE request_id = ? "
            "ORDER BY proposal_id",
            request_id,
        )
        return self._proposal_row(rows[0]) if rows else None

    def proposals(self) -> list[dict[str, Any]]:
        rows = self._state.query(
            f"SELECT {', '.join(PROPOSAL_COLUMNS)} FROM meeting_proposals ORDER BY proposal_id"
        )
        return [self._proposal_row(r) for r in rows]

    @staticmethod
    def _proposal_row(row: tuple[Any, ...]) -> dict[str, Any]:
        record = dict(zip(PROPOSAL_COLUMNS, row, strict=True))
        for key in ("members", "slots", "flags"):
            record[key] = json.loads(record[key])
        return record

    def approval(self, proposal_id: str) -> dict[str, Any] | None:
        rows = self._state.query(
            f"SELECT {', '.join(APPROVAL_COLUMNS)} FROM pending_approvals WHERE approval_id = ?",
            proposal_id,
        )
        if not rows:
            return None
        record = dict(zip(APPROVAL_COLUMNS, rows[0], strict=True))
        record["payload"] = json.loads(record["payload"])
        record["action_digests"] = json.loads(record["action_digests"] or "{}")
        record["on_behalf_of"] = record["on_behalf_of"] or record["requested_by"]
        return record

    def claim_approval(
        self,
        proposal_id: str,
        slot_id: str,
        *,
        hr_user: str,
        session_id: str,
        at: datetime,
        request_id: str,
    ) -> ApprovalClaim:
        """Bind HR's confirm to the waiting proposal and its digest, and use it once
        (MEET-07)."""
        approval = self.approval(proposal_id)
        proposal = self.proposal(proposal_id)
        if approval is None or proposal is None:
            return ApprovalClaim("unknown")
        slot = next((s for s in approval["payload"]["slots"] if s.get("slot_id") == slot_id), None)
        if approval["status"] == "confirmed" and approval["decided_by_request"] == request_id:
            # the same request, resumed
            return ApprovalClaim("ok", proposal, slot, approval["approved_digest"])
        if slot is None:
            return ApprovalClaim("unknown_slot", proposal)
        subject = approval["on_behalf_of"]
        if request_id == approval["request_id"] or (
            hr_user == subject and subject != approval["requested_by"]
        ):
            return ApprovalClaim("self_approval", proposal, slot)
        # A chat proposal is confirmed in its own session; one sent by email has no session
        # and is confirmed in any chat session of the HR user who asked.
        bound_session = approval["session_id"]
        if approval["requested_by"] != hr_user or (bound_session and bound_session != session_id):
            return ApprovalClaim("not_bound", proposal, slot)
        if approval["status"] != "pending":
            return ApprovalClaim("not_pending", proposal, slot)
        if at >= datetime.fromisoformat(approval["expires_at"]):
            self.finish(proposal_id, "expired", at=at)
            return ApprovalClaim("expired", self.proposal(proposal_id), slot)
        saved = approval["action_digests"].get(slot_id)
        now = self.slot_digests(
            proposal_id,
            approval["request_id"],
            subject,
            approval["payload"]["members"],
            proposal["flags"],
            [slot],
        )[slot_id]
        if saved is None or saved != now:
            self.finish(proposal_id, "declined", at=at)
            return ApprovalClaim("changed", self.proposal(proposal_id), slot)
        self._state.execute(
            "UPDATE pending_approvals SET status = 'confirmed', decided_at = ?, "
            "decided_by_request = ?, approved_digest = ? "
            "WHERE approval_id = ? AND status = 'pending'",
            _iso(at),
            request_id,
            saved,
            proposal_id,
        )
        claimed = self.approval(proposal_id)
        if claimed is None or claimed["decided_by_request"] != request_id:
            return ApprovalClaim("not_pending", proposal, slot)
        return ApprovalClaim("ok", proposal, slot, saved)

    def finish(self, proposal_id: str, status: str, *, at: datetime) -> None:
        """The proposal's final status, and its approval's to match."""
        if status not in APPROVAL_FOR:
            raise ValueError(f"unknown final status: {status}")
        when = _iso(at)
        self._state.execute(
            "UPDATE meeting_proposals SET status = ?, updated_at = ? WHERE proposal_id = ?",
            status,
            when,
            proposal_id,
        )
        self._state.execute(
            "UPDATE pending_approvals SET status = ?, decided_at = COALESCE(decided_at, ?) "
            "WHERE approval_id = ?",
            APPROVAL_FOR[status],
            when,
            proposal_id,
        )

    # --- booked meetings ---

    def save_event(
        self,
        *,
        event_id: str,
        proposal_id: str,
        request_id: str,
        team_id: str,
        start: str,
        end: str,
        attendees: list[str],
        status: str,
        created_at: datetime,
    ) -> None:
        self._state.execute(
            f"INSERT OR IGNORE INTO meeting_events ({', '.join(EVENT_COLUMNS)}) "
            f"VALUES ({', '.join('?' * len(EVENT_COLUMNS))})",
            event_id,
            proposal_id,
            request_id,
            team_id,
            start,
            end,
            json.dumps(attendees),
            status,
            _iso(created_at),
        )

    def events(self) -> list[dict[str, Any]]:
        rows = self._state.query(
            f"SELECT {', '.join(EVENT_COLUMNS)} FROM meeting_events ORDER BY start_at, event_id"
        )
        events = []
        for row in rows:
            record = dict(zip(EVENT_COLUMNS, row, strict=True))
            record["attendees"] = json.loads(record["attendees"])
            events.append(record)
        return events

    # --- chat follow-ups ---

    def save_followup(
        self,
        *,
        session_id: str,
        hr_user: str,
        request_id: str,
        route: str,
        fields: dict[str, Any],
        need: str,
        created_at: datetime,
        expires_at: datetime,
    ) -> None:
        """Keep a needs_info request for the session. A newer one replaces the open one."""
        when = _iso(created_at)
        self._state.execute(
            "UPDATE chat_followups SET status = 'superseded', closed_at = ?, closed_by = ? "
            "WHERE session_id = ? AND status = 'open' AND request_id != ?",
            when,
            request_id,
            session_id,
            request_id,
        )
        self._state.execute(
            f"INSERT OR IGNORE INTO chat_followups ({', '.join(FOLLOWUP_COLUMNS)}) "
            f"VALUES ({', '.join('?' * len(FOLLOWUP_COLUMNS))})",
            request_id,
            session_id,
            hr_user,
            route,
            json.dumps(fields, sort_keys=True),
            need,
            "open",
            when,
            _iso(expires_at),
            None,
            None,
        )

    def open_followup(
        self, session_id: str, hr_user: str, *, at: datetime
    ) -> dict[str, Any] | None:
        """The session's open follow-up for this HR user, or None. One past its time is
        marked `expired` and is not returned."""
        rows = self._state.query(
            f"SELECT {', '.join(FOLLOWUP_COLUMNS)} FROM chat_followups "
            "WHERE session_id = ? AND status = 'open'",
            session_id,
        )
        if not rows:
            return None
        record = self._followup_row(rows[0])
        if record["hr_user"] != hr_user:
            return None
        if at >= datetime.fromisoformat(record["expires_at"]):
            self.close_followup(record["request_id"], "expired", by_request=None, at=at)
            return None
        return record

    def close_followup(
        self, request_id: str, status: str, *, by_request: str | None, at: datetime
    ) -> None:
        if status not in ("merged", "expired", "superseded"):
            raise ValueError(f"unknown follow-up status: {status}")
        self._state.execute(
            "UPDATE chat_followups SET status = ?, closed_at = ?, closed_by = ? "
            "WHERE request_id = ? AND status = 'open'",
            status,
            _iso(at),
            by_request,
            request_id,
        )

    def followups(self) -> list[dict[str, Any]]:
        rows = self._state.query(
            f"SELECT {', '.join(FOLLOWUP_COLUMNS)} FROM chat_followups ORDER BY created_at, "
            "request_id"
        )
        return [self._followup_row(r) for r in rows]

    @staticmethod
    def _followup_row(row: tuple[Any, ...]) -> dict[str, Any]:
        record = dict(zip(FOLLOWUP_COLUMNS, row, strict=True))
        record["fields"] = json.loads(record["fields"])
        return record
