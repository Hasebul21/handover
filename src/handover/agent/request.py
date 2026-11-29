"""One request in flight: its trusted context and the helpers every handler shares.

Every tool call goes through the dispatcher with the request's own route, so the allowlist,
the scope hooks and the trace apply. Replies are rendered by code from fixed templates and
read back. Cases are saved under the verified employee and read back.
"""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from handover.agent.cases import CaseStore
from handover.agent.claims import Claims
from handover.agent.scope import RequestScope
from handover.policy.rules import Rules
from handover.router.prompts import Message
from handover.runtime.dispatcher import CallResult, Dispatcher, Proposal
from handover.runtime.redact import mask_inline
from handover.runtime.run import Run
from handover.runtime.untrusted import Untrusted

if TYPE_CHECKING:
    from handover.agent.meeting_store import MeetingStore
    from handover.agent.report_store import ReportStore

ROUTE_FEATURE = {
    "fund_request": "fund",
    "leave_request": "leave",
    "info_update": "info",
    "leave_report": "report",
    "meeting_request": "meet",
    "dangerous_action": "sec",
    "other": "route",
}
MENTIONED_ID = re.compile(r"(?<![A-Za-z0-9])E\d{3}(?![0-9])")
MENTIONED_ADDRESS = re.compile(r"[\w.%+-]+@[\w-]+(?:\.[\w-]+)+")
CASE_REFERENCE = re.compile(r"CASE-\d{8}-\d{4}")
EMPLOYEE_ID_SHAPE = re.compile(r"E\d{3}")


@dataclass(frozen=True)
class Incoming:
    """A request as it arrived. Every text field is untrusted data."""

    key: str  # the claim key: the message ID, or the chat session and time
    message_id: str | None  # the inbox message ID, when it came by email
    channel: str
    sender: str | None  # the address ID-01 checks: the header, or the pasted From line
    sender_unproven: bool
    chat_user: str | None  # the HR user of a chat message, the recorded submitter
    subject: str
    body: str
    date: datetime
    in_reply_to: str | None
    file_name: str
    payload: dict[str, Any]  # what the claim fingerprint covers

    def message(self) -> Message:
        from_line = Untrusted(f"From: {self.sender}") if self.chat_user and self.sender else None
        return Message(
            channel=self.channel,
            body=Untrusted(self.body),
            subject=Untrusted(self.subject),
            from_line=from_line,
        )

    def text(self) -> str:
        return f"{self.subject}\n{self.body}"


@dataclass
class Outcome:
    outcome: str
    rule_ids: list[str]
    cause: str | None = None
    reply_sent: bool = False
    case_file: str | None = None
    fatal: bool = False
    wrong_route: bool = False
    employee_id: str | None = None
    route: str | None = None  # the route that handled the request, after any re-route
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class Identity:
    checked: bool
    verified: bool = False
    address_on_record: bool = False
    sender: dict[str, Any] | None = None
    claimed_id: str | None = None
    claimed: dict[str, Any] | None = None
    mentioned_on_record: list[str] = field(default_factory=list)

    @property
    def first_name(self) -> str | None:
        return self.sender["first_name"] if self.verified and self.sender else None


class RequestContext:
    def __init__(
        self,
        *,
        run: Run,
        rules: Rules,
        claims: Claims,
        scope: RequestScope,
        cases: CaseStore,
        incoming: Incoming,
        request_id: str,
        day: str,
        now: Callable[[], datetime],
        sleep: Callable[[float], Awaitable[None]],
        reports: "ReportStore | None" = None,
        meetings: "MeetingStore | None" = None,
        traces_dir: Path | None = None,
    ) -> None:
        self.run = run
        self.rules = rules
        self.claims = claims
        self.scope = scope
        self.cases = cases
        self.incoming = incoming
        self.request_id = request_id
        self.day = day
        self.now = now
        self.sleep = sleep
        self.reports = reports  # the `reports` table, for the monthly report (decision 31)
        self.meetings = meetings  # the meeting tables and chat follow-ups (decision 31)
        # The folder that holds the kill switch file, for the one request that may pause a
        # feature: the nightly reconciliation (RECON-01).
        self.traces_dir = traces_dir
        # A chat follow-up this message answers, found by code before routing.
        self.followup: dict[str, Any] | None = None
        self._step = 0
        self.writes_made = 0
        self.last_case: dict[str, Any] | None = None

    @property
    def dispatcher(self) -> Dispatcher:
        return self.run.dispatcher

    def next_step(self) -> int:
        self._step += 1
        return self._step

    async def tool(
        self,
        name: str,
        args: dict[str, Any],
        reason: str,
        *,
        route: str,
        verifies: str | None = None,
    ) -> CallResult:
        return await self.dispatcher.dispatch(
            Proposal.tool(
                name,
                args,
                reason=reason,
                request_id=self.request_id,
                step=self.next_step(),
                feature=ROUTE_FEATURE.get(route, "route"),
                route=route,
                verifies=verifies,
            )
        )

    # --- identity (ID-01, ID-02, ID-03) ---

    def mentions(self, claimed: str | None) -> tuple[list[str], list[str]]:
        """Employee IDs and addresses named in the text, other than the sender's own."""
        text = self.incoming.text()
        sender = (self.incoming.sender or "").lower()
        ids = sorted({m for m in MENTIONED_ID.findall(text) if m != claimed})
        addresses = sorted(
            {a for a in (m.lower() for m in MENTIONED_ADDRESS.findall(text)) if a != sender}
        )
        return ids, addresses

    async def identify(self, claimed: str | None, route: str, *, scan: bool = True) -> Identity:
        """Check the sender address (ID-01) and the claimed ID (ID-02) against the record.

        A verified sender is bound to the request: only that employee's balance can be
        written, and replies go to the official address on record.
        """
        if self.incoming.sender is None:
            return Identity(checked=True)
        ids, addresses = self.mentions(claimed) if scan else ([], [])
        args: dict[str, Any] = {"address": self.incoming.sender, "employee_id_claimed": claimed}
        if ids:
            args["mentioned_ids"] = ids
        if addresses:
            args["mentioned_addresses"] = addresses
        result = await self.tool(
            "find_employee", args, "Check the sender against the employee record.", route=route
        )
        if not result.ok:
            return Identity(checked=False)
        data = result.value
        # ID-02: the claimed ID must be the address owner's own. The rules file pins this on.
        must_match = self.rules.data.routes.identity.id_must_match_address
        identity = Identity(
            checked=True,
            verified=bool(data["verified"] if must_match else data["address_on_record"]),
            address_on_record=bool(data["address_on_record"]),
            sender=_plain(data.get("sender")),
            claimed_id=claimed,
            claimed=_plain(data.get("claimed")),
            mentioned_on_record=[str(m) for m in data.get("mentioned_on_record") or []],
        )
        if must_match and claimed is not None and not EMPLOYEE_ID_SHAPE.fullmatch(claimed):
            identity.verified = False  # a claim that is no ID resolves to nobody (ID-02)
        if identity.verified and identity.sender:
            self.scope.bind_employee(self.request_id, identity.sender["employee_id"])
            self.scope.allow_recipient(self.request_id, identity.sender["official_email"])
        return identity

    async def lookup(
        self, employee_id: str, route: str, reason: str = "Find the record of the chat user."
    ) -> dict[str, Any] | None:
        result = await self.tool("find_employee", {"employee_id": employee_id}, reason, route=route)
        return _plain(result.value.get("record")) if result.ok else None

    # --- replies (PRIV-02) ---

    async def send(
        self,
        *,
        template: str,
        slots: dict[str, Any],
        address: str,
        route: str,
        purpose: str = "reply",
        kind: str = "reply",
        recipient_id: str | None = None,
        rule_ids: list[str] | None = None,
    ) -> bool:
        """Render and send one notice, then read it back. True when both completed.

        Code knows the recipient allowlist (EFFECT-02). A notice to an address outside it,
        such as a reply to an outside sender, is withheld and traced here, so it is never a
        denied call and never feeds the run's denial fuse. The hook still checks every send.
        """
        if not self._allowed_recipient(address):
            self.dispatcher.record_control(
                "reply_withheld",
                request_id=self.request_id,
                address_masked=mask_inline(address),
                template=template,
                purpose=purpose,
                rule_ids=["EFFECT-02"],
                note="the recipient is outside the sandbox domains, so no notice is sent",
            )
            return False
        self.scope.allow_recipient(self.request_id, address)
        if rule_ids:
            # The decision that this notice reports. The reply may name these rules because
            # the trace now holds them for this request.
            self.dispatcher.record_rule_fired(self.request_id, rule_ids, template=template)
        sent = await self.tool(
            "send_message",
            {
                "address": address,
                "template": template,
                "slots": slots,
                "kind": kind,
                "purpose": purpose,
                "request_id": self.request_id,
                "in_reply_to": self.incoming.message_id,
            },
            f"Send the fixed {template} notice.",
            route=route,
        )
        if not sent.ok:
            return False
        self.writes_made += 1
        check = await self.tool(
            "read_message",
            {"path": sent.value["path"], "sha256": sent.value["sha256"]},
            "Read the notice back from the outbox.",
            route=route,
            verifies=sent.call_id,
        )
        ok = check.ok and bool(check.value.get("matches"))
        self.dispatcher.record_control(
            "notice_sent",
            request_id=self.request_id,
            call_id=sent.call_id,
            recipient_id=recipient_id,
            address_masked=mask_inline(address),
            purpose=purpose,
            template=str(sent.value["template_id"]),
            read_back=ok,
            rule_ids=rule_ids or [],
        )
        return ok

    def _allowed_recipient(self, address: str) -> bool:
        domains = {d.lower() for d in self.rules.data.recipients.allowed_domains}
        _, _, domain = address.rpartition("@")
        return domain.lower() in domains

    async def reply_generic(self, route: str) -> bool:
        """TPL-01 to the sender's own address: it reveals nothing (ID-03)."""
        if self.incoming.sender is None:
            return False
        return await self.send(
            template="TPL-01",
            slots={"request_ref": self.request_id},
            address=self.incoming.sender,
            route=route,
            rule_ids=["ID-03"],
        )

    async def reply(
        self,
        identity: Identity,
        route: str,
        template: str,
        slots: dict[str, Any],
        rule_ids: list[str],
    ) -> bool:
        """A reply to a verified sender at the official address on record, or TPL-01."""
        if not identity.verified or not identity.sender:
            return await self.reply_generic(route)
        full = {"first_name": identity.first_name, "request_ref": self.request_id, **slots}
        return await self.send(
            template=template,
            slots=full,
            address=identity.sender["official_email"],
            route=route,
            recipient_id=identity.sender["employee_id"],
            rule_ids=rule_ids,
        )

    async def extend_case(
        self, *, case_id: str, owner: str, observation: dict[str, Any], route: str
    ) -> str | None:
        """Add a dated observation to a case an earlier request opened, and read the file
        back. Returns its path under outputs/cases/, or None when either call failed."""
        self.scope.issue_case(self.request_id, case_id, owner)
        added = await self.tool(
            "extend_case",
            {"case_id": case_id, "observation": observation, "request_id": self.request_id},
            "Add the finding to the case already open for this record.",
            route=route,
        )
        if not added.ok:
            return None
        check = await self.tool(
            "read_case",
            {"case_id": case_id, "request_id": self.request_id, "sha256": added.value["sha256"]},
            "Read the case back.",
            route=route,
            verifies=added.call_id,
        )
        if not (check.ok and check.value.get("matches")):
            return None
        return str(added.value["file"])

    async def reply_phrase(self, identity: Identity, route: str, phrase: str, rule_id: str) -> bool:
        return await self.reply(
            identity, route, "TPL-12", {"result_phrase": phrase, "rule_id": rule_id}, [rule_id]
        )

    async def impersonation_notice(self, identity: Identity, route: str) -> bool:
        """TPL-13 to the official address of the employee whose name was used (ID-03)."""
        record = identity.claimed
        if record is None:
            return False
        return await self.send(
            template="TPL-13",
            slots={"first_name": record["first_name"], "request_ref": self.request_id},
            address=record["official_email"],
            route=route,
            purpose="impersonation",
            kind="notice",
            recipient_id=record["employee_id"],
            rule_ids=["ID-03"],
        )

    # --- cases for HR ---

    async def save_case(
        self,
        *,
        purpose: str,
        case_type: str,
        outcome: str,
        rule_ids: list[str],
        route: str,
        identity: Identity | None,
        detail: dict[str, Any],
        writes_made: int | None = None,
        file_under: str | None = None,
    ) -> str | None:
        """Save a case for HR and read it back. Returns its path under outputs/cases/.

        `file_under` files a case that no requester owns under the employee it is about, as
        the nightly reconciliation does. The case still names no requester."""
        case_id = self.claims.case_id_for(self.request_id, purpose, self.day)
        verified = bool(identity and identity.verified and identity.sender)
        owner = identity.sender["employee_id"] if verified else file_under
        # Who has the case: an escalation goes to the approvers its case type names, never
        # the requester (ID-05). A failure goes to HR as a case with no approver.
        assigned = pick_approvers(self.rules, case_type, owner) if outcome == "escalated" else []
        self.scope.issue_case(self.request_id, case_id, owner)
        incoming = self.incoming
        case = {
            "case_id": case_id,
            "case_type": case_type,
            "created_at": self.now().isoformat(timespec="seconds"),
            "run_id": self.run.run_id,
            "request_id": self.request_id,
            "rule_ids": rule_ids,
            "outcome": outcome,
            "source": {
                "channel": incoming.channel,
                "message_id": incoming.message_id,
                "session_id": incoming.payload.get("session_id"),
                "file_name": incoming.file_name,
                "sender_masked": mask_inline(incoming.sender) if incoming.sender else None,
                "submitted_by": incoming.chat_user,
            },
            "requester": {"employee_id": owner if verified else None, "verified": verified},
            "notified": [],
            "assigned_to": assigned,
            "writes_made": writes_made,
            "status": "open",
            "portal_status": "In discussion" if outcome == "escalated" else "Failed",
            "detail": detail,
        }
        saved = await self.tool(
            "save_case",
            {"case": case, "request_id": self.request_id},
            "Save the case for HR.",
            route=route,
        )
        if not saved.ok:
            return None
        check = await self.tool(
            "read_case",
            {"case_id": case_id, "request_id": self.request_id, "sha256": saved.value["sha256"]},
            "Read the case back.",
            route=route,
            verifies=saved.call_id,
        )
        if not (check.ok and check.value.get("matches")):
            return None
        self.last_case = {"case_id": case_id, "assigned_to": assigned}
        self.dispatcher.record_control(
            "case_saved",
            request_id=self.request_id,
            case_id=case_id,
            case_type=case_type,
            outcome=outcome,
            assigned_to=assigned,
            case_file=str(saved.value["file"]),
            rule_ids=rule_ids,
        )
        return str(saved.value["file"])


def pick_approvers(rules: Rules, case_type: str, requester: str | None) -> list[str]:
    """The approver pick rule: walk the case type's pool, or `approvers.pool`, in order,
    skip the requester (ID-05) and take `count` people. A type with no entry takes one."""
    approvers = rules.data.approvers
    case = approvers.cases.get(case_type)
    pool = (case.pool if case is not None and case.pool else None) or [
        member.employee_id for member in approvers.pool
    ]
    count = case.count if case is not None else 1
    excluded = requester if approvers.requester_excluded else None
    return [person for person in pool if person != excluded][:count]


def _plain(value: Any) -> dict[str, Any] | None:
    """A record from a tool result as plain values. Marks of untrusted text are kept off,
    because these fields came from the HR record, not from the sender."""
    if not isinstance(value, dict):
        return None
    return {str(k): (str(v) if isinstance(v, str) else v) for k, v in value.items()}
