"""Feature 3: leave applications (LEAVE-01 to LEAVE-08).

The model extracts the fields once, and every value, the dates, the leave type and a
stated day count included, is grounded in the sender's text. Code does the rest:

1. A request with no dates, no type and no count is not a leave request: `wrong_route`.
2. Identity (ID-01 to ID-03) and the cross-user checks, shared with the fund feature.
3. The dates are read by code (LEAVE-05, LEAVE-06): a missing year comes from the email's
   date. Dates code cannot read, an end before the start, or a start in the past give
   `needs_info`.
4. Working days are counted by code from the holiday calendar (LEAVE-01). A day count the
   sender states never decides anything; the reply shows both when they differ.
5. Unpaid and other leave always escalate to HR Y as a case file (LEAVE-03, decision 8).
   A request that crosses the leave year escalates (LEAVE-07).
6. One plan: read the balance and any record of this message, read approved leave in the
   range (LEAVE-04), record the approval, read the record and the balance back. The sandbox
   re-checks the balance, the overlap and the day count inside the write.
7. A shortfall escalates to HR Y as a case file with the three options and changes nothing
   (LEAVE-03). The case holds a reason category only, never the sender's words (LEAVE-08).

The approval reply renders only after the read-back shows the written record.
"""

from datetime import date
from typing import Any

from handover import clock
from handover.agent import dedupe
from handover.agent.common import (
    claimed_id,
    commit,
    employee_of,
    fail_tool,
    needs,
    read_fields,
    stopped,
    verify_sender,
)
from handover.agent.daily_cap import DailyCap, day_of, escalate_over_cap
from handover.agent.request import Identity, Outcome
from handover.agent.request import RequestContext as Ctx
from handover.policy.arith import counted_days
from handover.policy.leave_dates import DateProblem, LeaveDates, resolve_dates
from handover.runtime.plan import Plan, PlanStep

ROUTE = "leave_request"
RULE = "LEAVE-02"
DHAKA = clock.COMPANY_TZ
DEFAULT_TYPE = "annual"  # a leave request that names no type is annual leave


async def handle_leave(ctx: Ctx) -> Outcome:
    extraction = await read_fields(ctx, ROUTE)
    if isinstance(extraction, Outcome):
        return extraction
    fields = extraction.fields or {}
    if all(
        fields.get(k) is None for k in ("start_date", "end_date", "leave_type", "stated_day_count")
    ):
        # Nothing in it is about leave: route it once more without this label (ROUTE-05).
        ctx.dispatcher.record_control(
            "wrong_route", request_id=ctx.request_id, route=ROUTE, rule_ids=["ROUTE-05"]
        )
        return Outcome("escalated", ["ROUTE-05"], wrong_route=True)

    identity = await verify_sender(ctx, ROUTE, claimed_id(fields), rule=RULE)
    if isinstance(identity, Outcome):
        return identity

    # --- LEAVE-05 and LEAVE-06: the dates, read by code ---
    try:
        dates = resolve_dates(fields.get("start_date"), fields.get("end_date"), _email_day(ctx))
    except DateProblem as problem:
        outcome = await needs(ctx, identity, "dates", "LEAVE-05", ROUTE)
        outcome.fields["date_problem"] = problem.reason
        return outcome
    if dates.start < _today(ctx):
        outcome = await needs(ctx, identity, "dates", "LEAVE-05", ROUTE)
        outcome.fields["date_problem"] = "in_the_past"
        return outcome

    # --- LEAVE-01: working days, counted by code ---
    days = counted_days(dates.start, dates.end, ctx.rules)
    if not days:
        outcome = await needs(ctx, identity, "dates", "LEAVE-05", ROUTE)
        outcome.fields["date_problem"] = "no_working_day"
        return outcome
    leave = Leave(
        employee_id=identity.sender["employee_id"],
        leave_type=fields.get("leave_type") or DEFAULT_TYPE,
        dates=dates,
        days=days,
        stated=_whole(fields.get("stated_day_count")),
        reason=fields.get("reason_category") or "not_stated",
    )

    # --- DEDUP-01: the same dates again are never actioned twice ---
    duplicate = await dedupe.check(
        ctx,
        identity,
        employee_id=leave.employee_id,
        route=ROUTE,
        parts={
            "start_date": leave.dates.start.isoformat(),
            "end_date": leave.dates.end.isoformat(),
        },
    )
    if duplicate is not None:
        return duplicate

    # --- decision 8 and LEAVE-07: what the agent never approves ---
    leave_rules = ctx.rules.data.leave
    if leave_rules.types[leave.leave_type].approval != "agent":
        return await escalate(ctx, identity, leave, "leave_shortfall", "LEAVE-03", "type")
    if dates.start.year != dates.end.year:
        return await escalate(ctx, identity, leave, "leave_year_crossing", "LEAVE-07", "year")

    return await approve(ctx, identity, leave)


class Leave:
    """One leave application as code checked it."""

    def __init__(
        self,
        *,
        employee_id: str,
        leave_type: str,
        dates: LeaveDates,
        days: list[date],
        stated: int | None,
        reason: str,
    ) -> None:
        self.employee_id = employee_id
        self.leave_type = leave_type
        self.dates = dates
        self.days = days
        self.stated = stated
        self.reason = reason

    @property
    def count(self) -> int:
        return len(self.days)

    @property
    def iso_days(self) -> list[str]:
        return [d.isoformat() for d in self.days]

    def rules(self, first: str) -> list[str]:
        """The deciding rule first, then LEAVE-01, and LEAVE-06 when the year was inferred."""
        rules = [first, "LEAVE-01"]
        if self.dates.year_from == "email_date":
            rules.append("LEAVE-06")
        return rules

    def fields(self) -> dict[str, Any]:
        """What `request_end` carries: dates, the code count and the stated count."""
        return {
            "leave_type": self.leave_type,
            "start_date": self.dates.start.isoformat(),
            "end_date": self.dates.end.isoformat(),
            "working_days": self.count,
            "counted_days": self.iso_days,
            "stated_day_count": self.stated,
            "count_decided_by": "code",
            "year_from": self.dates.year_from,
        }


async def approve(ctx: Ctx, identity: Identity, leave: Leave) -> Outcome:
    rules = ctx.rules.data
    key = ctx.incoming.key
    reads = rules.budgets.tool_read_attempts
    year = leave.dates.start.year
    day = day_of(ctx.rules, at=ctx.now())
    daily = DailyCap(ctx.claims.state, ctx.rules)
    over_limit: dict[str, str] = {}
    balance_args = {
        "employee_id": leave.employee_id,
        "leave_type": leave.leave_type,
        "year": year,
        "message_id": key,
    }
    write_args = {
        "message_id": key,
        "request_id": ctx.request_id,
        "employee_id": leave.employee_id,
        "leave_type": leave.leave_type,
        "start_date": leave.dates.start.isoformat(),
        "end_date": leave.dates.end.isoformat(),
        "working_days": leave.count,
        "counted_days": leave.iso_days,
    }
    plan = Plan(
        request_id=ctx.request_id,
        route=ROUTE,
        feature="leave",
        steps=(
            PlanStep(
                "get_leave_balance",
                balance_args,
                "Read the leave balance and any record for this message.",
                attempts=reads,
            ),
            PlanStep(
                "get_leave_records",
                {
                    "employee_id": leave.employee_id,
                    "start": leave.dates.start.isoformat(),
                    "end": leave.dates.end.isoformat(),
                    "status": "approved",
                },
                "Read approved leave that overlaps the dates.",
                attempts=reads,
            ),
            PlanStep("record_leave_approval", write_args, "Record the approved leave."),
            PlanStep(
                "get_leave_balance",
                balance_args,
                "Read the record and the balance back.",
                verifies=3,
                attempts=reads,
            ),
        ),
    )

    def matches(record: Any) -> bool:
        return (
            isinstance(record, dict)
            and all(
                record.get(k) == write_args[k]
                for k in (
                    "employee_id",
                    "leave_type",
                    "start_date",
                    "end_date",
                    "working_days",
                    "counted_days",
                    "request_id",
                )
            )
            and record.get("status") == "approved"
        )

    def check(number: int, data: dict[str, Any], seen: dict[int, Any]) -> str | None:
        if number == 1:
            if not data.get("found") or data.get("remaining_days") is None:
                return "no_balance"
            if data.get("leave_record_other_employee"):
                return "message_id_conflict"
            record = data.get("leave_record")
            if record is not None:
                return "already_applied" if matches(record) else "message_id_conflict"
            if data["remaining_days"] < leave.count:  # LEAVE-02: approve at the exact balance
                return "shortfall"
            return None
        if number == 2:
            if data.get("records"):
                return "overlap"
            # DAILY-01 sits on top of the balance and overlap checks, which have passed.
            limit = daily.over(day, "leave")
            if limit is not None:
                over_limit["kind"] = limit
                return "daily_cap"
            return None
        if number == 3:
            status = data.get("status")
            if status == "rejected":
                return "rejected_at_write"
            if status == "overlap":
                return "overlap"
            if status not in ("applied", "duplicate"):
                return "write_refused"
            return None
        if number == 4:
            written = seen.get(3) or {}
            remaining_ok = written.get("status") != "applied" or written.get(
                "remaining_days"
            ) == data.get("remaining_days")
            return (
                None if matches(data.get("leave_record")) and remaining_ok else "read_back_mismatch"
            )
        return None

    result = await commit(ctx, plan, check)
    # Count the effect as soon as the write is known to have landed, before any later step can
    # fail. A read-back that does not match leaves the write in place, so it still counts.
    if (result.data.get(3) or {}).get("status") in ("applied", "duplicate"):
        daily.record(day, "leave", ctx.request_id)
    failed = await stopped(
        ctx,
        identity,
        result,
        write_step=3,
        route=ROUTE,
        rule=RULE,
        stages={1: "balance_read", 2: "records_read", 3: "leave_write", 4: "read_back"},
    )
    if failed is not None:
        failed.fields.update(leave.fields())
        return failed
    data = result.data
    reason = result.end_reason

    if reason == "shortfall":
        remaining = (data.get(1) or {})["remaining_days"]
        return await escalate(
            ctx, identity, leave, "leave_shortfall", "LEAVE-03", "shortfall", remaining
        )
    if reason == "daily_cap":
        outcome = await escalate_over_cap(
            ctx,
            identity,
            feature="leave",
            route=ROUTE,
            limit=over_limit["kind"],
            day=day,
            extra={
                "leave_type": leave.leave_type,
                "start_date": leave.dates.start.isoformat(),
                "end_date": leave.dates.end.isoformat(),
                "working_days": leave.count,
            },
        )
        outcome.fields.update(leave.fields())
        return outcome
    if reason == "rejected_at_write":
        # The balance fell between the read and the write. The write changed nothing.
        remaining = (data.get(3) or {}).get("remaining_days")
        return await escalate(
            ctx, identity, leave, "leave_shortfall", "LEAVE-03", "shortfall", remaining
        )
    if reason == "overlap":
        sent = await ctx.reply_phrase(identity, ROUTE, "declined", "LEAVE-04")
        return Outcome(
            "declined",
            ["LEAVE-04"],
            reply_sent=sent,
            employee_id=leave.employee_id,
            fields={**leave.fields(), "write": "not_attempted"},
        )
    if reason in ("no_balance", "write_refused", "message_id_conflict"):
        outcome = await fail_tool(
            ctx, identity, route=ROUTE, rule=RULE, stage=reason, phrase="passed_to_hr"
        )
        outcome.fields.update(leave.fields())
        return outcome
    if reason == "read_back_mismatch":
        outcome = await fail_tool(
            ctx,
            identity,
            route=ROUTE,
            rule=RULE,
            stage="read_back",
            phrase="unconfirmed",
            writes=None,
            write_state="uncertain",
        )
        outcome.fields.update(leave.fields())
        return outcome
    if reason == "already_applied":
        # An earlier run wrote this record and stopped before its reply. Step 1 read it back,
        # so the balance before is the balance now plus the days the record holds.
        first = data.get(1) or {}
        remaining = first["remaining_days"]
        before = remaining + first["leave_record"]["working_days"]
        daily.record(day, "leave", ctx.request_id)
        sent = await _approved_reply(ctx, identity, leave, remaining, before)
        return Outcome(
            "completed",
            leave.rules(RULE),
            reply_sent=sent,
            employee_id=leave.employee_id,
            fields={**leave.fields(), "write": "applied_earlier"},
        )

    # Applied: the record was read back, so the approval renders now, with the balance read
    # before the write (step 1) next to the balance read back after it (step 4).
    remaining = (data.get(4) or {})["remaining_days"]
    before = (data.get(1) or {})["remaining_days"]
    sent = await _approved_reply(ctx, identity, leave, remaining, before)
    return Outcome(
        "completed",
        leave.rules(RULE),
        reply_sent=sent,
        employee_id=leave.employee_id,
        fields={**leave.fields(), "write": "applied"},
    )


async def _approved_reply(
    ctx: Ctx, identity: Identity, leave: Leave, remaining: int, before: int
) -> bool:
    """TPL-02. The balance before and after the write side by side. A stated count that
    differs is shown next to the code count (LEAVE-01)."""
    stated = leave.stated if leave.stated is not None and leave.stated != leave.count else None
    return await ctx.reply(
        identity,
        ROUTE,
        "TPL-02",
        {
            "leave_type": leave.leave_type,
            "start_date": leave.dates.start.isoformat(),
            "end_date": leave.dates.end.isoformat(),
            "days": leave.count,
            "remaining_days": remaining,
            "days_before": before,
            "stated_days": stated,
        },
        leave.rules(RULE),
    )


async def escalate(
    ctx: Ctx,
    identity: Identity,
    leave: Leave,
    case_type: str,
    rule: str,
    why: str,
    remaining: int | None = None,
) -> Outcome:
    """A case file for the leave approver: no balance changes and nobody waits (LEAVE-03,
    LEAVE-07). The case holds the reason category, never the sender's words (LEAVE-08)."""
    shortfall = leave.count - remaining if remaining is not None else None
    detail: dict[str, Any] = {
        "reason": why,
        "leave_type": leave.leave_type,
        "start_date": leave.dates.start.isoformat(),
        "end_date": leave.dates.end.isoformat(),
        "working_days": leave.count,
        "counted_days": leave.iso_days,
        "stated_day_count": leave.stated,
        "remaining_days": remaining,
        "shortfall_days": shortfall,
        "reason_category": leave.reason,
        "changes_balance": False,
    }
    if why == "shortfall":
        detail["options"] = list(ctx.rules.data.leave.shortfall.options)
    if why == "year":
        detail["days_by_year"] = {
            str(y): sum(1 for d in leave.days if d.year == y)
            for y in sorted({d.year for d in leave.days})
        }
    rules = [rule, "LEAVE-01", "LEAVE-08"]
    case = await ctx.save_case(
        purpose="escalation",
        case_type=case_type,
        outcome="escalated",
        rule_ids=rules,
        route=ROUTE,
        identity=identity,
        writes_made=0,
        detail=detail,
    )
    assigned = (ctx.last_case or {}).get("assigned_to", []) if case else []
    case_id = (ctx.last_case or {}).get("case_id") if case else None
    notified = []
    if case_id and rule == "LEAVE-03":
        # TPL-03 to each approver the pick rule chose, never the requester (ID-05).
        for approver in assigned:
            record = await ctx.lookup(approver, ROUTE, "Find the approver's official address.")
            if record is None:
                continue
            ok = await ctx.send(
                template="TPL-03",
                slots={
                    "case_id": case_id,
                    "employee_id": leave.employee_id,
                    "leave_type": leave.leave_type,
                    "start_date": leave.dates.start.isoformat(),
                    "end_date": leave.dates.end.isoformat(),
                    "days": leave.count,
                    "remaining_days": remaining,
                    "shortfall_days": shortfall,
                    "reason_category": leave.reason,
                },
                address=record["official_email"],
                route=ROUTE,
                purpose="escalation",
                kind="notice",
                recipient_id=approver,
                rule_ids=[rule],
            )
            if ok:
                notified.append(approver)
    ctx.dispatcher.record_control(
        "escalation",
        request_id=ctx.request_id,
        escalation_class=case_type,
        requester=leave.employee_id,
        recipients=assigned,
        case_file=case,
        rule_ids=rules,
    )
    sent = await ctx.reply_phrase(identity, ROUTE, "passed_to_hr", rule)
    return Outcome(
        "escalated",
        rules,
        reply_sent=sent,
        case_file=case,
        employee_id=employee_of(identity),
        fields={**leave.fields(), "case_type": case_type, "notified": notified},
    )


def _email_day(ctx: Ctx) -> date:
    """The day the email was sent, in Asia/Dhaka: the basis of a missing year (LEAVE-06)."""
    sent = ctx.incoming.date
    if sent.tzinfo is None:
        sent = sent.replace(tzinfo=DHAKA)
    return sent.astimezone(DHAKA).date()


def _today(ctx: Ctx) -> date:
    """The sandbox clock: the fixed day in the rules file, or today in Asia/Dhaka."""
    return clock.today(ctx.rules.data.clock, at=ctx.now())


def _whole(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return int(value) if float(value).is_integer() and value >= 0 else None
