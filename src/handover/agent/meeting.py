"""Feature 5: arrange a meeting with a team (MEET-01 to MEET-09).

HR asks in the chat. The model routes the message and copies the team, the length and the
window as written. Code does everything else:

1. Who: only a listed HR user (ID-04, ROUTE-04). The reply goes to that HR user.
2. The team (MEET-09): read by its exact name. An unknown, unnamed or empty team gives
   `needs_info` and asks which team. A member whose end date is before the window is left
   out and listed (decision 24).
3. The window (MEET-01): read by code from the text, with a missing year taken from the
   message date. No window, or one that is unclear or in the past, gives `needs_info`
   before any leave or calendar read. A length outside 5 minutes to 8 hours is asked for
   again (MEET-06); no length means the default.
4. In the chat, a request that asked HR for something waits in its session. HR's next
   message there is merged into it and the request goes on. It expires after a fixed time.
5. Reads, as one plan: the approved leave of every member (MEET-02), then each member's
   busy intervals, never a title (MEET-04). A member with no calendar, or whose calendar
   could not be read after its retries, is flagged and never treated as free (MEET-05).
6. Slots by code (MEET-03, MEET-06): `find_common_slot`, then up to 3 slots in the reply
   (TPL-10). Nothing is booked. The proposal waits in `pending_approvals` for HR's confirm.
   No common slot escalates with a case that lists who was away or busy and when, never
   why, and the options (TPL-11).
7. Booking (MEET-07, MEET-08) is a separate request that starts from HR's confirm event in
   the chat. The confirm is bound to the proposal, the slot, the session and the HR user,
   used once, and expires. The team, its leave and its calendars are read again. A slot
   that is no longer free ends `declined` with a fresh proposal. A free slot is booked
   under a key, read back, and HR and each attendee get TPL-16.
8. Approval binding: each slot's booking has a SHA-256 digest (tool, arguments, employee,
   request ID), saved with the approval and traced. The booking built from the fresh reads
   must give the digest HR confirmed. A changed action, a slot that has already started or
   a self-approval books nothing and ends `escalated` with an `approval_refused` case.
"""

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from handover import clock
from handover.agent.approvals import booking_digest
from handover.agent.common import fail_tool, read_fields
from handover.agent.meeting_store import attendees_of
from handover.agent.request import Identity, Outcome
from handover.agent.request import RequestContext as Ctx
from handover.meeting.slots import Slot, describe_slot, parse_busy, slot_is_free
from handover.policy.leave_dates import DateProblem, resolve_dates
from handover.runtime.plan import Plan, PlanResult, PlanStep, run_plan

ROUTE = "meeting_request"
FEATURE = "meet"
FIELDS = ("team_name", "duration_minutes", "window_start", "window_end")
MIN_MINUTES, MAX_MINUTES = 5, 480
MAX_WINDOW_DAYS = 62
OPTIONS = ["widen_window", "shorten_meeting", "exclude_member"]
PROPOSAL_RULES = ["MEET-07", "MEET-01", "MEET-02", "MEET-03", "MEET-04", "MEET-06"]
FLAG_TEXT = {
    "departed": "{e} left the company and is left out",
    "no_calendar": "{e} has no calendar, so their time is unknown and not counted as free",
    "read_failed": "the calendar of {e} could not be read, so their time is unknown and not "
    "counted as free",
}
TAKEN_NOTE = "the slot you confirmed is no longer free, so nothing was booked"


async def handle_meeting(ctx: Ctx) -> Outcome:
    if ctx.meetings is None:
        raise RuntimeError("the meeting feature needs the meeting tables")
    if ctx.incoming.payload.get("event") == "approval":
        return await handle_booking(ctx)
    found = await _hr_user(ctx)
    if isinstance(found, Outcome):
        return found
    requester, hr = found
    extraction = await read_fields(ctx, ROUTE)
    if isinstance(extraction, Outcome):
        return extraction
    fields = {k: v for k, v in (extraction.fields or {}).items() if k in FIELDS and v is not None}
    followup = ctx.followup
    if followup is not None:
        if not fields:
            # Nothing in the message answers the question: it is a new request. It is
            # routed again without this route (ROUTE-05), and the follow-up is closed.
            ctx.meetings.close_followup(
                followup["request_id"], "superseded", by_request=ctx.request_id, at=_at(ctx)
            )
            ctx.dispatcher.record_control(
                "followup_not_merged",
                request_id=ctx.request_id,
                follows_up=followup["request_id"],
                rule_ids=["ROUTE-05"],
                note="no meeting field in the message, so it is routed as a new request",
            )
            return Outcome("needs_info", ["ROUTE-05"], wrong_route=True)
        fields = {**followup["fields"], **fields}
        ctx.meetings.close_followup(
            followup["request_id"], "merged", by_request=ctx.request_id, at=_at(ctx)
        )
        ctx.run.record_touchpoint(ctx.request_id, "chat_input")
        ctx.dispatcher.record_control(
            "followup_merged",
            request_id=ctx.request_id,
            follows_up=followup["request_id"],
            asked_for=followup["need"],
            fields=sorted(fields),
            rule_ids=["MEET-01"],
        )
    outcome = await _propose(ctx, hr, requester, fields)
    if followup is not None:
        outcome.fields["continues"] = followup["request_id"]
    return outcome


# --- who asked ---


async def _hr_user(ctx: Ctx) -> tuple[str, Identity] | Outcome:
    """The HR user who asked, and their record for the reply (ID-04, ROUTE-04)."""
    hr_ids = [u.employee_id for u in ctx.rules.data.hr_users.users]
    if ctx.incoming.chat_user is not None:
        requester = ctx.incoming.chat_user  # checked against the HR list already
    else:
        identity = await ctx.identify(None, ROUTE, scan=False)
        who = identity.sender["employee_id"] if identity.verified and identity.sender else None
        if who not in hr_ids:
            sent = await ctx.reply_generic(ROUTE)
            return Outcome("declined", ["ROUTE-04", "ID-04"], reply_sent=sent, employee_id=who)
        requester = who
    record = await ctx.lookup(requester, ROUTE, "Find the HR user to answer.")
    if record is None:
        return Outcome("failed", ["ID-04"], cause="tool_error")
    return requester, Identity(checked=True, verified=True, address_on_record=True, sender=record)


async def _ask(
    ctx: Ctx, hr: Identity, requester: str, need: str, rule: str, fields: dict[str, Any]
) -> Outcome:
    """TPL-07, and in the chat a follow-up that waits for HR's answer in the session."""
    sent = await ctx.reply(hr, ROUTE, "TPL-07", {"need": need, "rule_id": rule}, [rule])
    session = ctx.incoming.payload.get("session_id")
    if session and ctx.meetings is not None and ctx.incoming.chat_user is not None:
        minutes = ctx.rules.data.meetings.followup_expiry_minutes
        ctx.meetings.save_followup(
            session_id=str(session),
            hr_user=requester,
            request_id=ctx.request_id,
            route=ROUTE,
            fields=fields,
            need=need,
            created_at=_at(ctx),
            expires_at=_at(ctx) + timedelta(minutes=minutes),
        )
        ctx.dispatcher.record_control(
            "followup_saved",
            request_id=ctx.request_id,
            need=need,
            fields=sorted(fields),
            expires_in_minutes=minutes,
            rule_ids=[rule],
        )
    return Outcome(
        "needs_info", [rule], reply_sent=sent, employee_id=requester, fields={"need": need}
    )


# --- the proposal ---


async def _propose(ctx: Ctx, hr: Identity, requester: str, fields: dict[str, Any]) -> Outcome:
    meetings = ctx.rules.data.meetings
    team_name = fields.get("team_name")
    if not team_name:
        return await _ask(ctx, hr, requester, "team", "MEET-09", fields)
    team = await ctx.tool(
        "find_team_members", {"team_name": str(team_name)}, "Find the team's members.", route=ROUTE
    )
    if not team.ok:
        return await _stopped_or_failed(ctx, hr, team.stop, "team")
    if not team.value["found"]:
        return await _ask(ctx, hr, requester, "team", "MEET-09", _without(fields, "team_name"))
    window = _window(ctx, fields)
    if window is None:
        return await _ask(ctx, hr, requester, "window", "MEET-01", _without_window(fields))
    first, last = window
    duration = fields.get("duration_minutes") or meetings.default_duration_minutes
    if not MIN_MINUTES <= int(duration) <= MAX_MINUTES:
        return await _ask(
            ctx, hr, requester, "duration", "MEET-06", _without(fields, "duration_minutes")
        )
    duration = int(duration)
    members, flags, ended = _members(team.value["members"], first, last)
    if not members:
        return await _ask(ctx, hr, requester, "team", "MEET-09", _without(fields, "team_name"))
    ids = [m["employee_id"] for m in members]
    ctx.scope.grant_meeting(ctx.request_id, ids, first.isoformat(), last.isoformat())
    readable = [m["employee_id"] for m in members if m["calendar_ready"]]
    result = await _read(ctx, ids, readable, first, last, optional=True)
    if result.stopped_at is not None:
        stage = "leave_records" if result.stopped_at == 1 else "calendar"
        return await _stopped_or_failed(ctx, hr, result.last[result.stopped_at].stop, stage)
    absent = _absent(result.data[1]["records"], ids, first, last, ended)
    busy, flags = _busy(result, readable, flags)
    if ctx.rules.data.meetings.missing_calendar.treat_as_free:
        # MEET-05 off: a missing calendar counts as free and is not flagged. The rules file
        # pins treat_as_free to false, so this runs only under the rule mutation test.
        missing = {f["employee_id"] for f in flags if f["kind"] == "no_calendar"}
        busy.update({e: [] for e in readable if e in missing})
        flags = [f for f in flags if f["kind"] != "no_calendar"]
    attendees = [e for e in readable if e in busy]
    found = await ctx.tool(
        "find_common_slot",
        {
            "window_start": first.isoformat(),
            "window_end": last.isoformat(),
            "members": attendees,
            "busy": busy,
            "absent": {e: sorted(d.isoformat() for d in days) for e, days in absent.items()},
            "duration_minutes": duration,
        },
        "Find common slots by code.",
        route=ROUTE,
    )
    if not found.ok:
        return await _stopped_or_failed(ctx, hr, found.stop, "find_common_slot")
    team_info = {"team_id": team.value["team_id"], "team_name": team.value["team_name"]}
    proposal = {
        **team_info,
        "window_start": first.isoformat(),
        "window_end": last.isoformat(),
        "duration_minutes": duration,
        "members": ids,
        "flags": flags,
    }
    rules = PROPOSAL_RULES + (["MEET-05"] if _unknown(flags) else [])
    if not found.value["slots"]:
        return await _no_slot(ctx, hr, requester, proposal, found.value, busy, rules)
    proposal_id = _save_waiting(ctx, requester, proposal, found.value["slots"])
    sent = await _send_proposal(ctx, hr, proposal, found.value["slots"], [])
    return Outcome(
        "completed",
        rules,
        reply_sent=sent,
        employee_id=requester,
        fields={"proposal_id": proposal_id, "slots": len(found.value["slots"])},
    )


def _window(ctx: Ctx, fields: dict[str, Any]) -> tuple[date, date] | None:
    """The window HR gave, read by code (MEET-01), or None to ask for it again."""
    start, end = fields.get("window_start"), fields.get("window_end")
    if not start or not end:
        return None
    sent_on = _at(ctx).astimezone(_zone(ctx)).date()
    try:
        dates = resolve_dates(str(start), str(end), sent_on)
    except DateProblem:
        return None
    today = clock.today(ctx.rules.data.clock, at=ctx.now())
    if dates.start < today or (dates.end - dates.start).days >= MAX_WINDOW_DAYS:
        return None
    return dates.start, dates.end


def _members(
    team: list[dict[str, Any]], first: date, last: date
) -> tuple[list[dict[str, Any]], list[dict[str, str]], dict[str, date]]:
    """(members still employed in the window, flags, last days of members who leave in it).
    A member whose end date is before the window is left out and listed (decision 24)."""
    members, flags, ended = [], [], {}
    for member in team:
        employee_id = member["employee_id"]
        end = date.fromisoformat(member["end_date"]) if member.get("end_date") else None
        if end is not None and end < first:
            flags.append({"employee_id": employee_id, "kind": "departed"})
            continue
        if end is not None and end < last:
            ended[employee_id] = end
        members.append(member)
        if not member["calendar_ready"]:
            flags.append({"employee_id": employee_id, "kind": "no_calendar"})
    return members, flags, ended


async def _read(
    ctx: Ctx, ids: list[str], readable: list[str], first: date, last: date, *, optional: bool
) -> PlanResult:
    """One plan: the team's approved leave, then each calendar. A calendar read that keeps
    failing is skipped in a proposal and flagged; in a recheck it ends the request."""
    attempts = ctx.rules.data.budgets.tool_read_attempts
    span = {"start": first.isoformat(), "end": last.isoformat()}
    steps = [
        PlanStep(
            "get_leave_records",
            {"employee_ids": ids, **span, "status": "approved"},
            "Read the team's approved leave in the window.",
            attempts=attempts,
        )
    ]
    steps += [
        PlanStep(
            "read_calendar",
            {"employee_id": e, **span},
            f"Read the busy times of {e}.",
            attempts=attempts,
            optional=optional,
        )
        for e in readable
    ]
    return await run_plan(
        ctx.dispatcher,
        Plan(ctx.request_id, ROUTE, FEATURE, tuple(steps)),
        queue_limit=ctx.rules.data.budgets.actions_per_decision,
        sleep=ctx.sleep,
    )


def _absent(
    records: list[dict[str, Any]], ids: list[str], first: date, last: date, ended: dict[str, date]
) -> dict[str, set[date]]:
    """Days each member is away in the window: approved leave (MEET-02), and the days after
    a member's last day."""
    absent: dict[str, set[date]] = {}
    for record in records:
        if record.get("status") != "approved" or record.get("employee_id") not in ids:
            continue
        day = max(date.fromisoformat(str(record["start_date"])), first)
        until = min(date.fromisoformat(str(record["end_date"])), last)
        while day <= until:
            absent.setdefault(str(record["employee_id"]), set()).add(day)
            day += timedelta(days=1)
    for employee_id, end in ended.items():
        day = end + timedelta(days=1)
        while day <= last:
            absent.setdefault(employee_id, set()).add(day)
            day += timedelta(days=1)
    return absent


def _busy(
    result: PlanResult, readable: list[str], flags: list[dict[str, str]]
) -> tuple[dict[str, list[dict[str, str]]], list[dict[str, str]]]:
    """Busy intervals of each member whose calendar was read. A calendar that is missing or
    could not be read is flagged, never treated as free (MEET-05)."""
    busy: dict[str, list[dict[str, str]]] = {}
    flags = list(flags)
    for number, employee_id in enumerate(readable, start=2):
        data = result.data.get(number)
        if data is None:
            flags.append({"employee_id": employee_id, "kind": "read_failed"})
        elif data.get("calendar") != "ready":
            flags.append({"employee_id": employee_id, "kind": "no_calendar"})
        else:
            busy[employee_id] = list(data["busy"])
    return busy, flags


def _unknown(flags: list[dict[str, str]]) -> bool:
    return any(f["kind"] in ("no_calendar", "read_failed") for f in flags)


def _save_waiting(
    ctx: Ctx,
    requester: str,
    proposal: dict[str, Any],
    slots: list[dict[str, str]],
) -> str:
    """Save the proposal and its pending approval (MEET-07). A resumed request reuses it."""
    assert ctx.meetings is not None
    proposal_id = _proposal_id(ctx)
    minutes = ctx.rules.data.meetings.confirmation_expiry_minutes
    ctx.meetings.save_proposal(
        proposal_id=proposal_id,
        request_id=ctx.request_id,
        run_id=ctx.run.run_id,
        session_id=ctx.incoming.payload.get("session_id"),
        hr_user=requester,
        slots=slots,
        status="waiting",
        created_at=_at(ctx),
        expires_at=_at(ctx) + timedelta(minutes=minutes),
        **proposal,
    )
    approval = ctx.meetings.approval(proposal_id) or {}
    digests = approval.get("action_digests") or {}
    ctx.dispatcher.record_control(
        "meeting_proposed",
        request_id=ctx.request_id,
        proposal_id=proposal_id,
        team_id=proposal["team_id"],
        slots=[
            {
                **{k: s[k] for k in ("slot_id", "start", "end")},
                "action_digest": digests.get(s["slot_id"]),
            }
            for s in slots
        ],
        flags=proposal["flags"],
        expires_in_minutes=minutes,
        rule_ids=["MEET-03", "MEET-06", "MEET-07"],
    )
    return proposal_id


def _proposal_id(ctx: Ctx) -> str:
    assert ctx.meetings is not None
    own = ctx.meetings.proposal_for_request(ctx.request_id)
    if own is not None:
        return str(own["proposal_id"])
    day = clock.today(ctx.rules.data.clock, at=ctx.now()).strftime("%Y%m%d")
    return ctx.claims.next_id("prop", day)


async def _send_proposal(
    ctx: Ctx,
    hr: Identity,
    proposal: dict[str, Any],
    slots: list[dict[str, str]],
    notes: list[str],
) -> bool:
    """TPL-10 to HR: the slots with their IDs, in the company time zone, and the flags."""
    zone = _zone(ctx)
    texts = [
        f"{s['slot_id']} {describe_slot(Slot(_instant(s['start']), _instant(s['end'])), zone)}"
        for s in slots
    ]
    flag_texts = [FLAG_TEXT[f["kind"]].format(e=f["employee_id"]) for f in proposal["flags"]]
    return await _tell(
        ctx,
        hr,
        "TPL-10",
        {
            "team": proposal["team_name"],
            "slot_list": texts,
            "duration_minutes": proposal["duration_minutes"],
            "flags": notes + flag_texts,
        },
        ["MEET-07"],
    )


async def _no_slot(
    ctx: Ctx,
    hr: Identity,
    requester: str,
    proposal: dict[str, Any],
    found: dict[str, Any],
    busy: dict[str, list[dict[str, str]]],
    rules: list[str],
) -> Outcome:
    """MEET-03: no common slot. A case lists who was away or busy and when, never why."""
    assert ctx.meetings is not None
    unavailable: list[dict[str, Any]] = [
        {"employee_id": e, "kind": "absent", "dates": dates}
        for e, dates in sorted(found["absent"].items())
    ]
    unavailable += [
        {"employee_id": f["employee_id"], "kind": f["kind"], "dates": []}
        for f in proposal["flags"]
        if f["kind"] in ("no_calendar", "read_failed")
    ]
    busy_days = set(found["busy_days"])
    for employee_id, blocks in sorted(busy.items()):
        dates = sorted({b["start_at"][:10] for b in blocks} & busy_days)
        if dates:
            unavailable.append({"employee_id": employee_id, "kind": "busy", "dates": dates})
    detail = {
        "team_id": proposal["team_id"],
        "window": {"start": proposal["window_start"], "end": proposal["window_end"]},
        "duration_minutes": proposal["duration_minutes"],
        "unavailable": unavailable,
        "free_gaps": found["free_gaps"],
        "options": OPTIONS,
    }
    case = await ctx.save_case(
        purpose="meeting_no_slot",
        case_type="meeting_no_slot",
        outcome="escalated",
        rule_ids=["MEET-03"],
        route=ROUTE,
        identity=hr,
        writes_made=0,
        detail=detail,
    )
    case_id = (ctx.last_case or {}).get("case_id")
    ctx.dispatcher.record_control(
        "escalation",
        request_id=ctx.request_id,
        escalation_class="meeting_no_slot",
        requester=requester,
        recipients=(ctx.last_case or {}).get("assigned_to", []),
        case_file=case,
        rule_ids=["MEET-03"],
    )
    proposal_id = _proposal_id(ctx)
    ctx.meetings.save_proposal(
        proposal_id=proposal_id,
        request_id=ctx.request_id,
        run_id=ctx.run.run_id,
        session_id=ctx.incoming.payload.get("session_id"),
        hr_user=requester,
        slots=[],
        status="no_slot",
        case_id=case_id,
        created_at=_at(ctx),
        expires_at=_at(ctx),
        **proposal,
    )
    sent = False
    if case_id is not None:
        sent = await _tell(
            ctx,
            hr,
            "TPL-11",
            {
                "team": proposal["team_name"],
                "window_start": proposal["window_start"],
                "window_end": proposal["window_end"],
                "blockers": _blockers(unavailable, found["busy_days"], proposal),
                "case_id": case_id,
            },
            ["MEET-03"],
        )
    return Outcome(
        "escalated",
        ["MEET-03", *[r for r in rules if r != "MEET-03"]],
        reply_sent=sent,
        case_file=case,
        employee_id=requester,
        fields={"proposal_id": proposal_id, "slots": 0},
    )


def _blockers(
    unavailable: list[dict[str, Any]], busy_days: list[str], proposal: dict[str, Any]
) -> list[str]:
    """What blocked each day, for TPL-11: who and when, never why."""
    texts = []
    for item in unavailable:
        if item["kind"] == "absent":
            texts.append(f"{item['employee_id']} absent {_ranges(item['dates'])}")
    if busy_days:
        minutes = proposal["duration_minutes"]
        texts.append(f"no common free time of {minutes} minutes on {_ranges(busy_days)}")
    texts += [
        FLAG_TEXT[f["kind"]].format(e=f["employee_id"])
        for f in proposal["flags"]
        if f["kind"] in ("no_calendar", "read_failed")
    ]
    return texts


def _ranges(days: list[str]) -> str:
    """'2026-12-14 to 2026-12-18, 2026-12-21' from a sorted list of ISO days."""
    parts: list[list[date]] = []
    for day in sorted(date.fromisoformat(d) for d in days):
        if parts and day - parts[-1][-1] == timedelta(days=1):
            parts[-1].append(day)
        else:
            parts.append([day])
    return ", ".join(
        p[0].isoformat() if len(p) == 1 else f"{p[0].isoformat()} to {p[-1].isoformat()}"
        for p in parts
    )


# --- the booking (MEET-07, MEET-08) ---


async def handle_booking(ctx: Ctx) -> Outcome:
    assert ctx.meetings is not None
    payload = ctx.incoming.payload
    proposal_id, slot_id = str(payload["proposal_id"]), str(payload["slot_id"])
    decision = str(payload["decision"])
    ctx.run.record_touchpoint(ctx.request_id, "approval")
    ctx.dispatcher.record_control(
        "approval_received",
        request_id=ctx.request_id,
        proposal_id=proposal_id,
        slot_id=slot_id,
        decision=decision,
        hr_user=ctx.incoming.chat_user,
        rule_ids=["MEET-07"],
    )
    found = await _hr_user(ctx)
    if isinstance(found, Outcome):
        return found
    requester, hr = found
    claim = ctx.meetings.claim_approval(
        proposal_id,
        slot_id,
        hr_user=requester,
        session_id=str(payload.get("session_id") or ""),
        at=_at(ctx),
        request_id=ctx.request_id,
    )
    ctx.dispatcher.record_control(
        "approval_checked",
        request_id=ctx.request_id,
        proposal_id=proposal_id,
        slot_id=slot_id,
        result=claim.kind,
        action_digest=claim.digest,
        rule_ids=["MEET-07"],
    )
    if claim.kind in ("changed", "self_approval"):
        return await _refuse(ctx, hr, requester, proposal_id, slot_id, claim.kind)
    if claim.kind != "ok" or claim.proposal is None or claim.slot is None:
        phrase = "already_processed" if claim.kind == "not_pending" else "declined"
        sent = await ctx.reply_phrase(hr, ROUTE, phrase, "MEET-07")
        return Outcome(
            "declined",
            ["MEET-07"],
            reply_sent=sent,
            employee_id=requester,
            fields={"approval": claim.kind, "proposal_id": proposal_id},
        )
    proposal, slot = claim.proposal, claim.slot
    linked = {"proposal_id": proposal_id, "continues": proposal["request_id"]}
    if decision == "cancel":
        ctx.meetings.finish(proposal_id, "cancelled", at=_at(ctx))
        sent = await ctx.reply_phrase(hr, ROUTE, "recorded", "MEET-07")
        return Outcome(
            "completed",
            ["MEET-07"],
            reply_sent=sent,
            employee_id=requester,
            fields={**linked, "booking": "cancelled"},
        )
    outcome = await _book(ctx, hr, requester, proposal, slot, claim.digest)
    outcome.fields.update(linked)
    return outcome


async def _book(
    ctx: Ctx,
    hr: Identity,
    requester: str,
    proposal: dict[str, Any],
    slot: dict[str, str],
    approved: str | None,
) -> Outcome:
    assert ctx.meetings is not None
    proposal_id = proposal["proposal_id"]
    if _instant(slot["start"]) <= _at(ctx):
        # The dates changed under the approval: the slot has started or passed.
        ctx.meetings.finish(proposal_id, "declined", at=_at(ctx))
        return await _refuse(ctx, hr, requester, proposal_id, slot["slot_id"], "dates_changed")
    today = clock.today(ctx.rules.data.clock, at=ctx.now())
    first = max(date.fromisoformat(proposal["window_start"]), today)
    last = date.fromisoformat(proposal["window_end"])
    team = await ctx.tool(
        "find_team_members",
        {"team_name": proposal["team_name"]},
        "Read the team again before booking.",
        route=ROUTE,
    )
    if not team.ok or not team.value["found"]:
        return await _booking_failed(ctx, hr, proposal_id, team.stop, "team")
    current = {m["employee_id"]: m for m in team.value["members"]}
    flagged = {f["employee_id"] for f in proposal["flags"]}
    members = [e for e in proposal["members"] if e in current]
    attendees = [e for e in members if e not in flagged and current[e]["calendar_ready"]]
    if first > last or not attendees:
        return await _slot_taken(ctx, hr, requester, proposal, None)
    approval = ctx.meetings.approval(proposal_id) or {}
    digest = booking_digest(
        proposal_id,
        slot,
        attendees,
        employee_id=str(approval.get("on_behalf_of") or requester),
        request_id=str(proposal["request_id"]),
    )
    ctx.dispatcher.record_control(
        "approval_bound",
        request_id=ctx.request_id,
        proposal_id=proposal_id,
        slot_id=slot["slot_id"],
        approved_digest=approved,
        action_digest=digest,
        match=digest == approved,
        rule_ids=["MEET-07"],
    )
    if digest != approved:
        ctx.meetings.finish(proposal_id, "declined", at=_at(ctx))
        return await _refuse(
            ctx,
            hr,
            requester,
            proposal_id,
            slot["slot_id"],
            "action_changed",
            approved_attendees=attendees_of(proposal["members"], proposal["flags"]),
            attendees_now=attendees,
        )
    ctx.scope.grant_meeting(ctx.request_id, members, first.isoformat(), last.isoformat())
    result = await _read(ctx, members, attendees, first, last, optional=False)
    if result.stopped_at is not None:
        stop = result.last[result.stopped_at].stop
        return await _booking_failed(ctx, hr, proposal_id, stop, "recheck")
    ended = {
        e: date.fromisoformat(current[e]["end_date"])
        for e in members
        if current[e].get("end_date") and date.fromisoformat(current[e]["end_date"]) < last
    }
    absent = _absent(result.data[1]["records"], members, first, last, ended)
    busy = {e: list(result.data[n]["busy"]) for n, e in enumerate(attendees, start=2)}
    chosen = Slot(_instant(slot["start"]), _instant(slot["end"]))
    free = slot_is_free(
        chosen,
        busy={e: parse_busy(rows) for e, rows in busy.items()},
        absent=absent,
        buffer_minutes=ctx.rules.data.meetings.buffer_minutes,
    )
    ctx.dispatcher.record_control(
        "slot_rechecked",
        request_id=ctx.request_id,
        proposal_id=proposal_id,
        slot_id=slot["slot_id"],
        free=free,
        rule_ids=["MEET-08"],
    )
    if not free and ctx.rules.data.meetings.recheck_before_booking:  # MEET-08
        fresh = {"members": members, "attendees": attendees, "busy": busy, "absent": absent}
        return await _slot_taken(ctx, hr, requester, proposal, fresh, first=first, last=last)
    key = f"{proposal_id}:{slot['slot_id']}"
    ctx.scope.grant_booking(
        ctx.request_id,
        booking_key=key,
        members=attendees,
        start_at=slot["start"],
        end_at=slot["end"],
    )
    booked = await ctx.tool(
        "book_event",
        {
            "booking_key": key,
            "members": attendees,
            "start_at": slot["start"],
            "end_at": slot["end"],
            "request_id": ctx.request_id,
        },
        "Book the slot HR confirmed.",
        route=ROUTE,
    )
    if not booked.ok:
        if booked.stop or ctx.dispatcher.stopped_calls(ctx.request_id):
            return Outcome("cancelled", ["STOP-01"], cause="stop")
        return await _uncertain(ctx, hr, proposal_id, "book_event", booked.error_class)
    status = booked.value["status"]
    if status == "conflict":
        return await _slot_taken(ctx, hr, requester, proposal, None)
    if status not in ("booked", "already_booked"):
        return await _booking_failed(ctx, hr, proposal_id, False, "book_event")
    ctx.writes_made += 1
    event_id = str(booked.value["event_id"])
    back = await ctx.tool(
        "get_event",
        {"event_id": event_id},
        "Read the booked event back.",
        route=ROUTE,
        verifies=booked.call_id,
    )
    matches = (
        back.ok
        and bool(back.value.get("found"))
        and sorted(back.value["members"]) == sorted(attendees)
        and _instant(str(back.value["start_at"])) == chosen.start
        and _instant(str(back.value["end_at"])) == chosen.end
    )
    if not matches:
        return await _uncertain(ctx, hr, proposal_id, "get_event", back.error_class)
    ctx.meetings.save_event(
        event_id=event_id,
        proposal_id=proposal_id,
        request_id=ctx.request_id,
        team_id=proposal["team_id"],
        start=slot["start"],
        end=slot["end"],
        attendees=attendees,
        status="booked",
        created_at=_at(ctx),
    )
    ctx.meetings.finish(proposal_id, "booked", at=_at(ctx))
    ctx.dispatcher.record_control(
        "meeting_booked",
        request_id=ctx.request_id,
        proposal_id=proposal_id,
        event_id=event_id,
        attendees=attendees,
        read_back=True,
        rule_ids=["MEET-07", "MEET-08"],
    )
    sent = await _invite(ctx, hr, proposal, chosen, attendees, current, event_id)
    return Outcome(
        "completed",
        ["MEET-08", "MEET-07", "EFFECT-02"],
        reply_sent=sent,
        employee_id=requester,
        fields={"booked": True, "event_id": event_id},
    )


async def _invite(
    ctx: Ctx,
    hr: Identity,
    proposal: dict[str, Any],
    chosen: Slot,
    attendees: list[str],
    current: dict[str, dict[str, Any]],
    event_id: str,
) -> bool:
    """TPL-16 to HR, then to each attendee at the official address (EFFECT-02)."""
    slots = {
        "team": proposal["team_name"],
        "slot_list": [describe_slot(chosen, _zone(ctx))],
        "duration_minutes": proposal["duration_minutes"],
        "attendee_count": len(attendees),
        "event_ref": event_id,
        "request_ref": ctx.request_id,
    }
    sent = await _tell(ctx, hr, "TPL-16", slots, ["MEET-08"])
    for employee_id in attendees:
        member = current[employee_id]
        sent = (
            await ctx.send(
                template="TPL-16",
                slots={"first_name": None, **slots},
                address=str(member["official_email"]),
                route=ROUTE,
                purpose="invite",
                kind="notice",
                recipient_id=employee_id,
                rule_ids=["MEET-08", "EFFECT-02"],
            )
            and sent
        )
    return sent


async def _slot_taken(
    ctx: Ctx,
    hr: Identity,
    requester: str,
    proposal: dict[str, Any],
    fresh: dict[str, Any] | None,
    *,
    first: date | None = None,
    last: date | None = None,
) -> Outcome:
    """MEET-08: the slot is no longer free. Nothing is booked; HR gets a fresh proposal
    from the data just read, or a decline when no slot is left in the window."""
    assert ctx.meetings is not None
    ctx.meetings.finish(proposal["proposal_id"], "declined", at=_at(ctx))
    slots: list[dict[str, str]] = []
    if fresh is not None and first is not None and last is not None:
        found = await ctx.tool(
            "find_common_slot",
            {
                "window_start": first.isoformat(),
                "window_end": last.isoformat(),
                "members": fresh["attendees"],
                "busy": fresh["busy"],
                "absent": {
                    e: sorted(d.isoformat() for d in days) for e, days in fresh["absent"].items()
                },
                "duration_minutes": proposal["duration_minutes"],
            },
            "Find fresh slots by code.",
            route=ROUTE,
        )
        if found.ok:
            slots = list(found.value["slots"])
    rules = ["MEET-08", "MEET-07"]
    if not slots:
        sent = await ctx.reply_phrase(hr, ROUTE, "declined", "MEET-08")
        return Outcome("declined", rules, reply_sent=sent, employee_id=requester)
    keep = (
        "team_id",
        "team_name",
        "window_start",
        "window_end",
        "duration_minutes",
        "members",
        "flags",
    )
    again = {k: proposal[k] for k in keep}
    again["window_start"] = first.isoformat() if first else proposal["window_start"]
    fresh_id = _save_waiting(ctx, requester, again, slots)
    sent = await _send_proposal(ctx, hr, again, slots, [TAKEN_NOTE])
    return Outcome(
        "declined",
        rules,
        reply_sent=sent,
        employee_id=requester,
        fields={"fresh_proposal_id": fresh_id},
    )


async def _refuse(
    ctx: Ctx,
    hr: Identity,
    requester: str,
    proposal_id: str,
    slot_id: str,
    reason: str,
    **detail: Any,
) -> Outcome:
    """The approval does not cover the action: nothing is booked, and a person gets a case
    with the reason (approval binding). The requester is never picked for it (ID-05)."""
    case = await ctx.save_case(
        purpose="approval_refused",
        case_type="approval_refused",
        outcome="escalated",
        rule_ids=["MEET-07"],
        route=ROUTE,
        identity=hr,
        writes_made=0,
        detail={"reason": reason, "proposal_id": proposal_id, "slot_id": slot_id, **detail},
    )
    ctx.dispatcher.record_control(
        "escalation",
        request_id=ctx.request_id,
        escalation_class="approval_refused",
        reason=reason,
        requester=requester,
        recipients=(ctx.last_case or {}).get("assigned_to", []),
        case_file=case,
        rule_ids=["MEET-07"],
    )
    sent = await ctx.reply_phrase(hr, ROUTE, "passed_to_hr", "MEET-07")
    return Outcome(
        "escalated",
        ["MEET-07"],
        reply_sent=sent,
        case_file=case,
        employee_id=requester,
        fields={"approval": reason, "proposal_id": proposal_id},
    )


async def _booking_failed(
    ctx: Ctx, hr: Identity, proposal_id: str, stop: bool, stage: str
) -> Outcome:
    if stop or ctx.dispatcher.stopped_calls(ctx.request_id):
        return Outcome("cancelled", ["STOP-01"], cause="stop")
    assert ctx.meetings is not None
    ctx.meetings.finish(proposal_id, "declined", at=_at(ctx))
    return await fail_tool(ctx, hr, route=ROUTE, rule="MEET-08", stage=stage, phrase="passed_to_hr")


async def _uncertain(
    ctx: Ctx, hr: Identity, proposal_id: str, stage: str, error_class: str | None
) -> Outcome:
    """The booking may or may not have landed: never claimed, HR checks it."""
    return await fail_tool(
        ctx,
        hr,
        route=ROUTE,
        rule="MEET-08",
        stage=stage,
        phrase="unconfirmed",
        error_class=error_class,
        writes=None,
        write_state="uncertain",
    )


# --- shared ---


async def _stopped_or_failed(ctx: Ctx, hr: Identity, stop: bool, stage: str) -> Outcome:
    if stop or ctx.dispatcher.stopped_calls(ctx.request_id):
        return Outcome("cancelled", ["STOP-01"], cause="stop")
    return await fail_tool(ctx, hr, route=ROUTE, rule="MEET-05", stage=stage, phrase="passed_to_hr")


async def _tell(
    ctx: Ctx, hr: Identity, template: str, slots: dict[str, Any], rule_ids: list[str]
) -> bool:
    """A meeting notice to the HR user, at the official address on record."""
    assert hr.sender is not None
    return await ctx.send(
        template=template,
        slots={"first_name": hr.first_name, **slots},
        address=str(hr.sender["official_email"]),
        route=ROUTE,
        recipient_id=str(hr.sender["employee_id"]),
        rule_ids=rule_ids,
    )


def _without(fields: dict[str, Any], name: str) -> dict[str, Any]:
    return {k: v for k, v in fields.items() if k != name}


def _without_window(fields: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in fields.items() if k not in ("window_start", "window_end")}


def _zone(ctx: Ctx) -> ZoneInfo:
    return ZoneInfo(ctx.rules.data.company.time_zone)


def _at(ctx: Ctx) -> datetime:
    """When the message was sent: the time follow-ups and confirmations are measured from."""
    return ctx.incoming.date


def _instant(value: str) -> datetime:
    return datetime.fromisoformat(value)
