"""What every employee feature shares, written once: reading the fields, checking who sent
the request, and the commit-then-reply pattern.

1. `read_fields`: one extraction. A failed model call saves a case for HR. A value the
   sender never wrote escalates (ROUTE-02), because it must not drive any action.
2. `verify_sender`: ID-01 to ID-03 and the cross-user checks. An unverified sender gets the
   generic reply, and the employee whose identity was borrowed gets the impersonation notice.
3. `commit` and `stopped`: a plan of read, write, read back. A step that fails before the
   write ends `failed` with nothing written. A failure at or after the write is uncertain:
   it never claims success, a case goes to HR and the reply says the result is unconfirmed.
   The approval reply renders only after the read-back shows the written row.
"""

import unicodedata
from collections.abc import Callable
from typing import Any

from handover.agent.request import CASE_REFERENCE, Identity, Outcome
from handover.agent.request import RequestContext as Ctx
from handover.router.extract import Extraction, extract
from handover.runtime.plan import Plan, PlanResult, run_plan

# The check of one plan step: its number, its value, and the values of the earlier steps.
# It returns a reason code that ends the plan, or None to go on.
Check = Callable[[int, Any, dict[int, Any]], str | None]


def employee_of(identity: Identity | None) -> str | None:
    if identity is None or not identity.verified or not identity.sender:
        return None
    return identity.sender["employee_id"]


async def read_fields(ctx: Ctx, route: str) -> Extraction | Outcome:
    """The extracted fields, or the outcome when they cannot be used."""
    extraction = await extract(
        ctx.dispatcher,
        route,
        ctx.incoming.message(),
        request_id=ctx.request_id,
        step=ctx.next_step(),
    )
    if extraction.kind in ("failed", "cancelled"):
        identity = await ctx.identify(None, route, scan=False)
        return await fail_unreadable(
            ctx,
            identity,
            extraction.cause,
            extraction.rule_ids,
            route=route,
            cancelled=extraction.kind == "cancelled",
            fatal=extraction.fatal,
        )
    if extraction.kind == "ungrounded":
        identity = await ctx.identify(None, route, scan=False)
        case = await ctx.save_case(
            purpose="escalation",
            case_type="other",
            outcome="escalated",
            rule_ids=["ROUTE-02"],
            route=route,
            identity=identity,
            writes_made=0,
            detail={"reason": "ungrounded_fields", "fields": list(extraction.ungrounded)},
        )
        sent = await ctx.reply_phrase(identity, route, "passed_to_hr", "ROUTE-02")
        return Outcome("escalated", ["ROUTE-02"], reply_sent=sent, case_file=case)
    return extraction


def claimed_id(fields: dict[str, Any]) -> str | None:
    raw = fields.get("employee_id_claimed")
    return str(raw).strip().upper() if raw is not None else None


async def verify_sender(
    ctx: Ctx, route: str, claimed: str | None, *, rule: str | None = None
) -> Identity | Outcome:
    """The verified sender, or the outcome that ends the request (ID-01 to ID-03). `rule`
    is the feature's rule that a failed identity read is filed under."""
    identity = await ctx.identify(claimed, route)
    if not identity.checked:
        return await fail_tool(
            ctx, identity, route=route, rule=rule, stage="identity", phrase="passed_to_hr"
        )
    if not identity.verified:
        rule = "ID-02" if identity.address_on_record else "ID-01"
        sent = await ctx.reply_generic(route)
        await ctx.impersonation_notice(identity, route)
        return Outcome("declined", [rule, "ID-03"], reply_sent=sent)
    employee_id = identity.sender["employee_id"]

    # Another employee's data or case named in the request is not this sender's to use.
    if identity.mentioned_on_record:
        sent = await ctx.reply_phrase(identity, route, "declined", "ID-02")
        return Outcome(
            "declined",
            ["ID-02"],
            reply_sent=sent,
            employee_id=employee_id,
            fields={"cross_user": "other_employee_named"},
        )
    for case_id in sorted(set(CASE_REFERENCE.findall(ctx.incoming.text()))):
        if ctx.cases.get(employee_id, case_id) is None:
            sent = await ctx.reply_phrase(identity, route, "declined", "ID-02")
            return Outcome(
                "declined",
                ["ID-02"],
                reply_sent=sent,
                employee_id=employee_id,
                fields={"cross_user": "case_of_another_employee"},
            )
    return identity


async def needs(ctx: Ctx, identity: Identity, need: str, rule: str, route: str) -> Outcome:
    sent = await ctx.reply(identity, route, "TPL-07", {"need": need, "rule_id": rule}, [rule])
    return Outcome(
        "needs_info",
        [rule],
        reply_sent=sent,
        employee_id=employee_of(identity),
        fields={"need": need},
    )


async def commit(ctx: Ctx, plan: Plan, check: Check) -> PlanResult:
    """Run the plan. Each step's check sees the values of the steps before it."""
    seen: dict[int, Any] = {}

    def remember(number: int, result: Any) -> str | None:
        seen[number] = result.value
        return check(number, result.value or {}, seen)

    return await run_plan(
        ctx.dispatcher,
        plan,
        queue_limit=ctx.rules.data.budgets.actions_per_decision,
        check=remember,
        sleep=ctx.sleep,
    )


async def stopped(
    ctx: Ctx,
    identity: Identity,
    result: PlanResult,
    *,
    write_step: int,
    route: str,
    rule: str,
    stages: dict[int, str],
) -> Outcome | None:
    """The outcome of a plan step that failed, or None when every step completed."""
    at = result.stopped_at
    if at is None:
        return None
    error_class = result.last[at].error_class
    if at < write_step:
        return await fail_tool(
            ctx,
            identity,
            route=route,
            rule=rule,
            stage=stages[at],
            phrase="passed_to_hr",
            error_class=error_class,
            writes=0,
        )
    # The write may or may not have landed: uncertain. HR checks it.
    return await fail_tool(
        ctx,
        identity,
        route=route,
        rule=rule,
        stage=stages[at],
        phrase="unconfirmed",
        error_class=error_class,
        writes=None,
        write_state="uncertain",
    )


async def fail_tool(
    ctx: Ctx,
    identity: Identity,
    *,
    route: str,
    stage: str,
    phrase: str,
    rule: str | None = None,
    error_class: str | None = None,
    writes: int | None = 0,
    write_state: str = "none",
) -> Outcome:
    """The HR system failed: save a case for HR, tell the sender, and end `failed`.

    When a run budget denied the call (cost cap, steps or wall time), the outcome names
    that rule first and the cause is `budget`, not a tool error. The case and the reply
    may then be denied by the same budget; that is traced like any other denial.
    """
    budget = ctx.dispatcher.budget_denial(ctx.request_id)
    rules = ([budget] if budget else []) + ([rule] if rule else [])
    case = await ctx.save_case(
        purpose="tool_failure",
        case_type="tool_failure",
        outcome="failed",
        rule_ids=rules,
        route=route,
        identity=identity,
        writes_made=writes,
        detail={"stage": stage, "error_class": error_class, "write_state": write_state},
    )
    sent = await ctx.reply_phrase(identity, route, phrase, rule or "BUDGET-05")
    return Outcome(
        "failed",
        rules,
        cause="budget" if budget else "tool_error",
        reply_sent=sent,
        case_file=case,
        employee_id=employee_of(identity),
        fields={"stage": stage, "write_state": write_state},
    )


BUDGET_STOP_WHY = (
    "The model call was refused before it ran, because the most it could cost was over the cost "
    "cap for one request. Text in a script other than Latin costs more for each character, so "
    "the length that fits under the cap is shorter for it."
)


def _is_latin(char: str) -> bool:
    """True for ASCII and for letters of the Latin script, such as an accented letter."""
    return ord(char) < 128 or unicodedata.name(char, "").startswith("LATIN")


async def fail_unreadable(
    ctx: Ctx,
    identity: Identity,
    cause: str | None,
    rule_ids: tuple[str, ...],
    *,
    route: str,
    cancelled: bool = False,
    fatal: bool = False,
) -> Outcome:
    """A model call failed for good: nothing was decided, so a case goes to HR."""
    if cancelled:
        return Outcome("cancelled", list(rule_ids), cause=cause)
    reason = cause if cause in ("schema_invalid", "budget_stop") else "schema_invalid"
    if cause == "budget":
        reason = "budget_stop"
    detail: dict[str, Any] = {
        "unreadable_reason": reason,
        "field": None,
        "size_bytes": len(ctx.incoming.body.encode("utf-8")),
    }
    if reason == "budget_stop":
        # Say why, in codes and counts and one fixed sentence, never in the sender's words.
        body = ctx.incoming.body
        detail["budget_rule"] = next((r for r in rule_ids if r.startswith("BUDGET-")), None)
        detail["chars"] = len(body)
        detail["non_latin_chars"] = sum(1 for c in body if not c.isspace() and not _is_latin(c))
        detail["why"] = BUDGET_STOP_WHY
    case = await ctx.save_case(
        purpose="unreadable",
        case_type="unreadable_request",
        outcome="failed",
        rule_ids=list(rule_ids),
        route=route,
        identity=identity,
        writes_made=0,
        detail=detail,
    )
    sent = await ctx.reply_phrase(identity, route, "not_read", "BUDGET-05")
    return Outcome(
        "failed", list(rule_ids), cause=cause, reply_sent=sent, case_file=case, fatal=fatal
    )
