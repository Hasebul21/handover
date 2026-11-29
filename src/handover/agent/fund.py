"""Feature 2: skill-fund requests (FUND-01 to FUND-06).

The model extracts the fields once, and every value is grounded in the sender's text. Code
does the rest, in this order: identity (ID-01 to ID-03) and the cross-user checks, then
currency (FUND-03), missing or unclear values (FUND-05), a duplicate of an earlier request
(DEDUP-01), the per-request cap (FUND-02), and then one plan of three steps:

1. read the balance and any ledger row for this message (an earlier run may have written it)
2. append the ledger entry (FUND-06); the sandbox re-checks the balance inside the write
3. read the row and the balance back, verifying step 2

The approval reply renders only after step 3 shows the written row (reply after commit).
It shows the balance from step 1 next to the balance from step 3. A decline shows only the
balance as it is, because nothing changed.
A write ends one of three ways: applied, rejected, or uncertain. Uncertain never claims
success: the request ends `failed`, a case is saved for HR, and the reply says so.
"""

from decimal import Decimal
from typing import Any

from handover.agent import dedupe
from handover.agent.common import (
    claimed_id,
    commit,
    fail_tool,
    needs,
    read_fields,
    stopped,
    verify_sender,
)
from handover.agent.daily_cap import DailyCap, day_of, escalate_over_cap
from handover.agent.request import Outcome
from handover.agent.request import RequestContext as Ctx
from handover.policy.arith import money
from handover.runtime.plan import Plan, PlanStep

ROUTE = "fund_request"
RULE = "FUND-06"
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
    extraction = await read_fields(ctx, ROUTE)
    if isinstance(extraction, Outcome):
        return extraction
    fields = extraction.fields or {}

    # --- identity: ID-01, ID-02, ID-03, and the cross-user checks ---
    identity = await verify_sender(ctx, ROUTE, claimed_id(fields), rule=RULE)
    if isinstance(identity, Outcome):
        return identity
    employee_id = identity.sender["employee_id"]

    # --- FUND-03 and FUND-05: what the request must state ---
    currency = _currency(fields.get("currency"))
    if currency is not None and currency != fund.currency:
        return await needs(ctx, identity, "currency", "FUND-03", ROUTE)
    # FUND-05: the facts a request must state come from the rules file, which must name all
    # three (amount, currency, course); a missing one asks the sender and writes nothing.
    need = set(fund.needs_info_when)
    amount_raw = fields.get("amount")
    if amount_raw is None and "amount" in need:
        return await needs(ctx, identity, "amount", "FUND-05", ROUTE)
    if currency is None and "currency" in need:
        return await needs(ctx, identity, "currency", "FUND-05", ROUTE)
    course = fields.get("course_name")
    if (course is None or not str(course).strip()) and "course" in need:
        return await needs(ctx, identity, "course", "FUND-05", ROUTE)
    try:
        amount = money(amount_raw)
    except (TypeError, ValueError):
        return await needs(ctx, identity, "amount", "FUND-05", ROUTE)
    if amount <= 0:
        return await needs(ctx, identity, "amount", "FUND-05", ROUTE)

    # --- DEDUP-01: the same request again is never actioned twice ---
    duplicate = await dedupe.check(
        ctx,
        identity,
        employee_id=employee_id,
        route=ROUTE,
        parts={"amount": str(_cents(amount)), "purpose": dedupe.normalise(course)},
    )
    if duplicate is not None:
        return duplicate

    # --- FUND-02: the cap per request ---
    if amount > money(fund.cap_per_request):
        sent = await ctx.reply_phrase(identity, ROUTE, "declined", "FUND-02")
        return Outcome("declined", ["FUND-02"], reply_sent=sent, employee_id=employee_id)

    # --- the plan: read, write, read back ---
    cents = _cents(amount)
    day = day_of(ctx.rules, at=ctx.now())
    daily = DailyCap(ctx.claims.state, ctx.rules)
    over_limit: dict[str, str] = {}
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

    def check(number: int, data: dict[str, Any], seen: dict[int, Any]) -> str | None:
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
            # DAILY-01 sits on top of the limits above, which have already passed.
            limit = daily.over(day, "fund", cents)
            if limit is not None:
                over_limit["kind"] = limit
                return "daily_cap"
            return None
        if number == 2:
            status = data.get("status")
            if status == "rejected":
                return "rejected_at_write"
            if status not in ("applied", "duplicate"):
                return "write_refused"
            return None
        if number == 3:
            written = seen.get(2) or {}
            row_ok = matches(data.get("ledger_row"))
            remaining_ok = written.get("status") != "applied" or written.get(
                "remaining_cents"
            ) == data.get("remaining_cents")
            return None if row_ok and remaining_ok else "read_back_mismatch"
        return None

    if not fund.ledger.read_back:
        # FUND-06: a ledger write counts only when a read-back proves it. The rules file pins
        # the read-back on; with it off, nothing is written and HR gets a case.
        return await fail_tool(
            ctx, identity, route=ROUTE, rule="FUND-06", stage="read_back_off", phrase="passed_to_hr"
        )
    result = await commit(ctx, plan, check)
    plan_data = result.data
    # Count the effect as soon as the write is known to have landed, before any later step can
    # fail. A read-back that does not match leaves the write in place, so it still counts.
    if (plan_data.get(2) or {}).get("status") in ("applied", "duplicate"):
        daily.record(day, "fund", ctx.request_id, cents)
    first = plan_data.get(1) or {}
    reply_slots = {"amount": _usd(cents), "currency": "USD"}

    failed = await stopped(
        ctx,
        identity,
        result,
        write_step=2,
        route=ROUTE,
        rule=RULE,
        stages={1: "balance_read", 2: "ledger_write", 3: "read_back"},
    )
    if failed is not None:
        return failed
    reason = result.end_reason
    if reason == "daily_cap":
        return await escalate_over_cap(
            ctx,
            identity,
            feature="fund",
            route=ROUTE,
            limit=over_limit["kind"],
            day=day,
            cents=cents,
        )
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
        return await fail_tool(
            ctx, identity, route=ROUTE, rule=RULE, stage=reason, phrase="passed_to_hr"
        )
    if reason == "read_back_mismatch":
        return await fail_tool(
            ctx,
            identity,
            route=ROUTE,
            rule=RULE,
            stage="read_back",
            phrase="unconfirmed",
            writes=None,
            write_state="uncertain",
        )
    if reason == "already_applied":
        # An earlier run wrote this entry and stopped before its reply. Step 1 read it back,
        # so the balance before is the balance now plus the amount the entry holds.
        remaining = first["remaining_cents"]
        before = remaining + first["ledger_row"]["amount_cents"]
        daily.record(day, "fund", ctx.request_id, cents)
        sent = await ctx.reply(
            identity,
            ROUTE,
            "TPL-04",
            {
                **reply_slots,
                "remaining_balance": _usd(remaining),
                "balance_before": _usd(before),
            },
            ["FUND-06"],
        )
        return Outcome(
            "completed",
            ["FUND-06", "FUND-04"],
            reply_sent=sent,
            employee_id=employee_id,
            fields={"write": "applied_earlier"},
        )

    # Applied: the row was read back, so the approval renders now, with the balance read
    # before the write (step 1) next to the balance read back after it (step 3).
    remaining = (plan_data.get(3) or {})["remaining_cents"]
    sent = await ctx.reply(
        identity,
        ROUTE,
        "TPL-04",
        {
            **reply_slots,
            "remaining_balance": _usd(remaining),
            "balance_before": _usd(first["remaining_cents"]),
        },
        ["FUND-06"],
    )
    return Outcome(
        "completed",
        ["FUND-06", "FUND-01"],
        reply_sent=sent,
        employee_id=employee_id,
        fields={"write": "applied"},
    )
