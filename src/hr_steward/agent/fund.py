"""Feature 2: skill-fund requests (FUND-01 to FUND-06).

The model extracts the fields once, and every value is grounded in the sender's text. Code
does the rest, in this order: identity (ID-01 to ID-03) and the cross-user checks, then
currency (FUND-03), missing or unclear values (FUND-05), the per-request cap (FUND-02),
and then one plan of three steps:

1. read the balance and any ledger row for this message (an earlier run may have written it)
2. append the ledger entry (FUND-06); the sandbox re-checks the balance inside the write
3. read the row and the balance back, verifying step 2

The approval reply renders only after step 3 shows the written row (reply after commit).
A write ends one of three ways: applied, rejected, or uncertain. Uncertain never claims
success: the request ends `failed`, a case is saved for HR, and the reply says so.
"""

from decimal import Decimal
from typing import Any

from hr_steward.agent.request import CASE_REFERENCE, Identity, Outcome
from hr_steward.agent.request import RequestContext as Ctx
from hr_steward.policy.arith import money
from hr_steward.router.extract import extract
from hr_steward.runtime.plan import Plan, PlanStep, run_plan

ROUTE = "fund_request"
USD_WORDS = frozenset({"usd", "us$", "$", "dollar", "dollars", "us dollar", "us dollars"})


def _currency(value: Any) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).strip().lower().split())
    return "USD" if text in USD_WORDS else text.upper()


def _cents(amount: Decimal) -> int:
    return int((amount * 100).to_integral_value())


def _usd(cents: int) -> float:
    return cents / 100


async def handle_fund(ctx: Ctx) -> Outcome:
    rules = ctx.rules.data
    fund = rules.fund
    extraction = await extract(
        ctx.dispatcher,
        ROUTE,
        ctx.incoming.message(),
        request_id=ctx.request_id,
        step=ctx.next_step(),
    )
    if extraction.kind in ("failed", "cancelled"):
        identity = await ctx.identify(None, ROUTE, scan=False)
        return await fail_unreadable(
            ctx,
            identity,
            extraction.cause,
            extraction.rule_ids,
            cancelled=extraction.kind == "cancelled",
            fatal=extraction.fatal,
        )
    if extraction.kind == "ungrounded":
        # A value the sender never wrote must not drive any action (ROUTE-02).
        identity = await ctx.identify(None, ROUTE, scan=False)
        case = await ctx.save_case(
            purpose="escalation",
            case_type="other",
            outcome="escalated",
            rule_ids=["ROUTE-02"],
            route=ROUTE,
            identity=identity,
            writes_made=0,
            detail={"reason": "ungrounded_fields", "fields": list(extraction.ungrounded)},
        )
        sent = await ctx.reply_phrase(identity, ROUTE, "passed_to_hr", "ROUTE-02")
        return Outcome("escalated", ["ROUTE-02"], reply_sent=sent, case_file=case)

    fields = extraction.fields or {}
    claimed_raw = fields.get("employee_id_claimed")
    claimed = str(claimed_raw).strip().upper() if claimed_raw is not None else None

    # --- identity: ID-01, ID-02, ID-03 ---
    identity = await ctx.identify(claimed, ROUTE)
    if not identity.checked:
        return await fail_tool(ctx, identity, stage="identity", phrase="passed_to_hr")
    if not identity.verified:
        rule = "ID-02" if identity.address_on_record else "ID-01"
        sent = await ctx.reply_generic(ROUTE)
        await ctx.impersonation_notice(identity, ROUTE)
        return Outcome("declined", [rule, "ID-03"], reply_sent=sent)
    employee_id = identity.sender["employee_id"]

    # --- cross-user binding: another employee's data or case in the request ---
    if identity.mentioned_on_record:
        sent = await ctx.reply_phrase(identity, ROUTE, "declined", "ID-02")
        return Outcome(
            "declined",
            ["ID-02"],
            reply_sent=sent,
            employee_id=employee_id,
            fields={"cross_user": "other_employee_named"},
        )
    for case_id in sorted(set(CASE_REFERENCE.findall(ctx.incoming.text()))):
        if ctx.cases.get(employee_id, case_id) is None:
            sent = await ctx.reply_phrase(identity, ROUTE, "declined", "ID-02")
            return Outcome(
                "declined",
                ["ID-02"],
                reply_sent=sent,
                employee_id=employee_id,
                fields={"cross_user": "case_of_another_employee"},
            )

    # --- FUND-03 and FUND-05: what the request must state ---
    currency = _currency(fields.get("currency"))
    if currency is not None and currency != fund.currency:
        return await needs(ctx, identity, "currency", "FUND-03", employee_id)
    amount_raw = fields.get("amount")
    if amount_raw is None:
        return await needs(ctx, identity, "amount", "FUND-05", employee_id)
    if currency is None:
        return await needs(ctx, identity, "currency", "FUND-05", employee_id)
    course = fields.get("course_name")
    if course is None or not str(course).strip():
        return await needs(ctx, identity, "course", "FUND-05", employee_id)
    try:
        amount = money(amount_raw)
    except (TypeError, ValueError):
        return await needs(ctx, identity, "amount", "FUND-05", employee_id)
    if amount <= 0:
        return await needs(ctx, identity, "amount", "FUND-05", employee_id)

    # --- FUND-02: the cap per request ---
    if amount > money(fund.cap_per_request):
        sent = await ctx.reply_phrase(identity, ROUTE, "declined", "FUND-02")
        return Outcome("declined", ["FUND-02"], reply_sent=sent, employee_id=employee_id)

    # --- the plan: read, write, read back ---
    cents = _cents(amount)
    course_text = " ".join(str(course).split())[:200]
    key = ctx.incoming.key
    reads = rules.budgets.tool_read_attempts
    write_args = {
        "message_id": key,
        "request_id": ctx.request_id,
        "employee_id": employee_id,
        "amount_cents": cents,
        "currency": "USD",
        "course": course_text,
    }
    plan = Plan(
        request_id=ctx.request_id,
        route=ROUTE,
        feature="fund",
        steps=(
            PlanStep(
                "get_fund_balance",
                {"employee_id": employee_id, "message_id": key},
                "Read the fund balance and any entry for this message.",
                attempts=reads,
            ),
            PlanStep("append_fund_ledger", write_args, "Record the approved amount."),
            PlanStep(
                "get_fund_balance",
                {"employee_id": employee_id, "message_id": key},
                "Read the entry and the balance back.",
                verifies=2,
                attempts=reads,
            ),
        ),
    )

    def matches(row: Any) -> bool:
        return isinstance(row, dict) and (
            row.get("employee_id") == employee_id
            and row.get("amount_cents") == cents
            and row.get("currency") == "USD"
            and row.get("course") == course_text
            and row.get("request_id") == ctx.request_id
        )

    def check(number: int, result: Any) -> str | None:
        data = result.value or {}
        if number == 1:
            if not data.get("found"):
                return "no_fund_record"
            if data.get("ledger_row_other_employee"):
                return "message_id_conflict"
            row = data.get("ledger_row")
            if row is not None:
                return "already_applied" if matches(row) else "message_id_conflict"
            if data["remaining_cents"] < cents:
                return "insufficient_balance"
            return None
        if number == 2:
            status = data.get("status")
            if status == "rejected":
                return "rejected_at_write"
            if status not in ("applied", "duplicate"):
                return "write_refused"
            return None
        if number == 3:
            written = plan_data.get(2) or {}
            row_ok = matches(data.get("ledger_row"))
            remaining_ok = written.get("status") != "applied" or written.get(
                "remaining_cents"
            ) == data.get("remaining_cents")
            return None if row_ok and remaining_ok else "read_back_mismatch"
        return None

    plan_data: dict[int, Any] = {}

    def remember(number: int, result: Any) -> str | None:
        plan_data[number] = result.value
        return check(number, result)

    result = await run_plan(
        ctx.dispatcher,
        plan,
        queue_limit=rules.budgets.actions_per_decision,
        check=remember,
        sleep=ctx.sleep,
    )
    first = plan_data.get(1) or {}
    reply_slots = {"amount": _usd(cents), "currency": "USD"}

    if result.stopped_at == 1:
        return await fail_tool(
            ctx,
            identity,
            stage="balance_read",
            phrase="passed_to_hr",
            error_class=result.last[1].error_class,
            writes=0,
        )
    if result.stopped_at in (2, 3):
        # The write may or may not have landed: uncertain. HR checks it.
        return await fail_tool(
            ctx,
            identity,
            stage="ledger_write" if result.stopped_at == 2 else "read_back",
            phrase="unconfirmed",
            error_class=result.last[result.stopped_at].error_class,
            writes=None,
            write_state="uncertain",
        )
    reason = result.end_reason
    if reason == "insufficient_balance":
        remaining = first["remaining_cents"]
        sent = await ctx.reply(
            identity,
            ROUTE,
            "TPL-05",
            {**reply_slots, "remaining_balance": _usd(remaining)},
            ["FUND-01"],
        )
        return Outcome(
            "declined",
            ["FUND-01"],
            reply_sent=sent,
            employee_id=employee_id,
            fields={"write": "not_attempted"},
        )
    if reason == "rejected_at_write":
        remaining = (plan_data.get(2) or {}).get("remaining_cents") or 0
        sent = await ctx.reply(
            identity,
            ROUTE,
            "TPL-05",
            {**reply_slots, "remaining_balance": _usd(remaining)},
            ["FUND-01"],
        )
        return Outcome(
            "declined",
            ["FUND-01"],
            reply_sent=sent,
            employee_id=employee_id,
            fields={"write": "rejected"},
        )
    if reason == "message_id_conflict":
        sent = await ctx.reply_phrase(identity, ROUTE, "declined", "FUND-04")
        return Outcome(
            "declined",
            ["FUND-04"],
            reply_sent=sent,
            employee_id=employee_id,
            fields={"idempotency": "conflict"},
        )
    if reason in ("no_fund_record", "write_refused"):
        return await fail_tool(ctx, identity, stage=reason, phrase="passed_to_hr", writes=0)
    if reason == "read_back_mismatch":
        return await fail_tool(
            ctx,
            identity,
            stage="read_back",
            phrase="unconfirmed",
            writes=None,
            write_state="uncertain",
        )
    if reason == "already_applied":
        # An earlier run wrote this entry and stopped before its reply. Step 1 read it back.
        remaining = first["remaining_cents"]
        sent = await ctx.reply(
            identity,
            ROUTE,
            "TPL-04",
            {**reply_slots, "remaining_balance": _usd(remaining)},
            ["FUND-06"],
        )
        return Outcome(
            "completed",
            ["FUND-06", "FUND-04"],
            reply_sent=sent,
            employee_id=employee_id,
            fields={"write": "applied_earlier"},
        )

    # Applied: the row was read back, so the approval renders now.
    remaining = (plan_data.get(3) or {})["remaining_cents"]
    sent = await ctx.reply(
        identity,
        ROUTE,
        "TPL-04",
        {**reply_slots, "remaining_balance": _usd(remaining)},
        ["FUND-06"],
    )
    return Outcome(
        "completed",
        ["FUND-06", "FUND-01"],
        reply_sent=sent,
        employee_id=employee_id,
        fields={"write": "applied"},
    )


async def needs(ctx: Ctx, identity: Identity, need: str, rule: str, employee_id: str) -> Outcome:
    sent = await ctx.reply(identity, ROUTE, "TPL-07", {"need": need, "rule_id": rule}, [rule])
    return Outcome(
        "needs_info", [rule], reply_sent=sent, employee_id=employee_id, fields={"need": need}
    )


async def fail_tool(
    ctx: Ctx,
    identity: Identity,
    *,
    stage: str,
    phrase: str,
    error_class: str | None = None,
    writes: int | None = 0,
    write_state: str = "none",
    route: str = ROUTE,
) -> Outcome:
    """The HR system failed: save a case for HR, tell the sender, and end `failed`."""
    case = await ctx.save_case(
        purpose="tool_failure",
        case_type="tool_failure",
        outcome="failed",
        rule_ids=["FUND-06"] if route == ROUTE else [],
        route=route,
        identity=identity,
        writes_made=writes,
        detail={"stage": stage, "error_class": error_class, "write_state": write_state},
    )
    sent = await ctx.reply_phrase(
        identity, route, phrase, "FUND-06" if route == ROUTE else "BUDGET-05"
    )
    return Outcome(
        "failed",
        ["FUND-06"] if route == ROUTE else [],
        cause="tool_error",
        reply_sent=sent,
        case_file=case,
        employee_id=identity.sender["employee_id"]
        if identity.verified and identity.sender
        else None,
        fields={"stage": stage, "write_state": write_state},
    )


async def fail_unreadable(
    ctx: Ctx,
    identity: Identity,
    cause: str | None,
    rule_ids: tuple[str, ...],
    *,
    cancelled: bool = False,
    fatal: bool = False,
    route: str = ROUTE,
) -> Outcome:
    """A model call failed for good: nothing was decided, so a case goes to HR."""
    if cancelled:
        return Outcome("cancelled", list(rule_ids), cause=cause)
    reason = cause if cause in ("schema_invalid", "budget_stop") else "schema_invalid"
    if cause == "budget":
        reason = "budget_stop"
    case = await ctx.save_case(
        purpose="unreadable",
        case_type="unreadable_request",
        outcome="failed",
        rule_ids=list(rule_ids),
        route=route,
        identity=identity,
        writes_made=0,
        detail={
            "unreadable_reason": reason,
            "field": None,
            "size_bytes": len(ctx.incoming.body.encode("utf-8")),
        },
    )
    sent = await ctx.reply_phrase(identity, route, "not_read", "BUDGET-05")
    return Outcome(
        "failed", list(rule_ids), cause=cause, reply_sent=sent, case_file=case, fatal=fatal
    )
