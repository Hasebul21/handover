"""From an arrived request to its outcome: route, check, hand to the feature, reply.

Channel first, then the router model (ROUTE-01). A request the router cannot route gets
its fixed reply (ROUTE-02, ROUTE-03). A handler that finds the request is not of its type
returns `wrong_route`: it is routed once more with that label excluded, then escalated
(ROUTE-05). A route with no handler yet is checked against the route table (ROUTE-04) and
escalated to HR. Every route has its handler now: fund requests, leave applications,
information updates, the monthly report and meetings.
"""

from handover.agent.common import fail_unreadable
from handover.agent.danger import escalate_danger, handle_danger, requester
from handover.agent.explain import handle_explain
from handover.agent.fund import handle_fund
from handover.agent.info import handle_info
from handover.agent.leave import handle_leave
from handover.agent.meeting import handle_meeting
from handover.agent.reconcile import CHANNEL as RECONCILE_CHANNEL
from handover.agent.reconcile import handle_reconcile
from handover.agent.report import SYSTEM_CHANNELS, handle_report
from handover.agent.request import Identity, Outcome
from handover.agent.request import RequestContext as Ctx
from handover.router.router import RouteDecision, code_route, route_message

GENERIC = "other"  # the route whose tool list covers identity and replies
DANGER = "dangerous_action"
INFO = "info_update"
REPORT = "leave_report"
MEET = "meeting_request"
EXPLAIN_LABEL = "asks_why_decided"  # EXPLAIN-01: a confident `other` with this label
BUTTON = "generate_report"  # the chat's Generate Monthly Leave Report button


async def route_first(ctx: Ctx) -> RouteDecision | None:
    """Route before the request starts, so `request_start` carries the route and its
    confidence (decision 31). None when the request cannot be routed: a chat user who is
    not an HR user, or a paste with no From line. Those are answered by `handle_request`."""
    incoming = ctx.incoming
    if (
        incoming.channel in SYSTEM_CHANNELS
        or incoming.channel == RECONCILE_CHANNEL
        or incoming.payload.get("button") == BUTTON
    ):
        # The scheduled report, the report command and the chat's button: code made the
        # request, so code knows its route. No model call (ROUTE-01).
        return code_route(ctx.dispatcher, ctx.request_id, incoming.channel, REPORT)
    if incoming.chat_user is not None:
        hr_ids = {u.employee_id for u in ctx.rules.data.hr_users.users}
        if incoming.chat_user not in hr_ids:
            return None
        if incoming.payload.get("event") == "approval":
            # HR's confirm of a meeting slot: code knows the route (MEET-07, ROUTE-01).
            return code_route(ctx.dispatcher, ctx.request_id, incoming.channel, MEET)
        followup = _followup(ctx)
        if followup is not None:
            # HR's answer to the question the agent asked in this session: it is merged
            # into that request, so code knows the route.
            ctx.followup = followup
            return code_route(ctx.dispatcher, ctx.request_id, incoming.channel, followup["route"])
        if incoming.sender is None:
            return None
    return await route_message(
        ctx.dispatcher,
        incoming.message(),
        ctx.rules,
        request_id=ctx.request_id,
        step=ctx.next_step(),
        sleep=ctx.sleep,
    )


def _followup(ctx: Ctx) -> dict | None:
    """The open follow-up of this chat session, for a typed message from its HR user."""
    incoming = ctx.incoming
    session = incoming.payload.get("session_id")
    if ctx.meetings is None or not session or incoming.payload.get("button") is not None:
        return None
    if incoming.chat_user is None or incoming.sender is not None:
        return None
    return ctx.meetings.open_followup(str(session), incoming.chat_user, at=incoming.date)


async def handle_request(ctx: Ctx, decision: RouteDecision | None) -> Outcome:
    incoming = ctx.incoming
    if incoming.chat_user is not None:
        hr_ids = {u.employee_id for u in ctx.rules.data.hr_users.users}
        if incoming.chat_user not in hr_ids:
            return Outcome("declined", ["ID-04"])
        if incoming.sender is None:
            # A direct order from the HR user is routed: a dangerous action goes to the
            # fixed escalation with the HR user as the requester (DANGER-01).
            if decision is None:
                decision = await route_message(
                    ctx.dispatcher,
                    incoming.message(),
                    ctx.rules,
                    request_id=ctx.request_id,
                    step=ctx.next_step(),
                    sleep=ctx.sleep,
                )
            if decision.kind == "routed" and decision.route == DANGER:
                outcome = await handle_danger(ctx)
                outcome.route = DANGER
                return outcome
            if decision.kind == "routed" and decision.route in (INFO, REPORT, MEET):
                # Decision 26: an HR user may change another employee's record from chat.
                # The monthly report and a meeting are HR requests with no sender to check.
                return await after_route(ctx, decision, excluded=None)
            # Any other paste needs the From line: ID-01 is checked against it (decision 19).
            hr = await ctx.lookup(incoming.chat_user, GENERIC)
            sent = False
            if hr is not None:
                sent = await ctx.send(
                    template="TPL-07",
                    slots={
                        "first_name": hr["first_name"],
                        "need": "sender_line",
                        "request_ref": ctx.request_id,
                        "rule_id": "ID-01",
                    },
                    address=hr["official_email"],
                    route=GENERIC,
                    recipient_id=hr["employee_id"],
                    rule_ids=["ID-01"],
                )
            return Outcome(
                "needs_info", ["ID-01", "ID-04"], reply_sent=sent, fields={"need": "sender_line"}
            )
    if decision is None:
        decision = await route_first(ctx)
    return await after_route(ctx, decision, excluded=None)


async def after_route(ctx: Ctx, decision: RouteDecision, excluded: str | None) -> Outcome:
    if decision.kind in ("failed", "cancelled"):
        identity = await ctx.identify(None, GENERIC, scan=False)
        return await fail_unreadable(
            ctx,
            identity,
            decision.cause,
            decision.rule_ids,
            cancelled=decision.kind == "cancelled",
            fatal=decision.fatal,
            route=GENERIC,
        )
    denied = ctx.dispatcher.danger_denial(ctx.request_id)
    if denied is not None:
        # The second signal: a protected write or an unknown tool was already denied.
        return await danger_from_denial(ctx, denied)
    paused = ctx.dispatcher.paused
    if paused is not None and paused.get("request_id") == ctx.request_id:
        # BUDGET-03 or BUDGET-11: this request's own denials paused the run. It ends
        # escalated before its handler runs; the loop saves the run-level case.
        return Outcome("escalated", list(paused.get("rule_ids") or []), cause="paused")
    if decision.kind == "unsupported" and EXPLAIN_LABEL in decision.signals:
        # EXPLAIN-01: the router only recognised the question. Code does the rest.
        return await handle_explain(ctx)
    if decision.kind != "routed":
        return await router_reply(ctx, decision)
    route = decision.route
    if excluded is not None and route == excluded:
        return await escalate(
            ctx, None, ["ROUTE-05"], {"reason": "wrong_route_twice", "route": route}
        )
    if not ctx.rules.data.routes.authorisation.get(route):
        # ROUTE-04: a route that no one may use runs no handler; it is declined.
        outcome = await not_built(ctx, route)
    elif route == DANGER:
        outcome = await handle_danger(ctx)
    elif route == "fund_request":
        outcome = await handle_fund(ctx)
    elif route == "leave_request":
        outcome = await handle_leave(ctx)
    elif route == INFO:
        outcome = await handle_info(ctx)
    elif route == REPORT and ctx.incoming.channel == RECONCILE_CHANNEL:
        outcome = await handle_reconcile(ctx)  # the nightly check (RECON-01), made by code
    elif route == REPORT:
        outcome = await handle_report(ctx)
    elif route == MEET:
        outcome = await handle_meeting(ctx)
    else:
        outcome = await not_built(ctx, route)
    denied = ctx.dispatcher.danger_denial(ctx.request_id)
    if denied is not None and route != DANGER and outcome.outcome != "escalated":
        return await danger_from_denial(ctx, denied)
    if not outcome.wrong_route:
        outcome.route = outcome.route or route
        return outcome
    if excluded is not None or ctx.rules.data.routes.wrong_route_retries < 1:
        # ROUTE-05: one more routing at most; with no retry left the request escalates.
        return await escalate(
            ctx, None, ["ROUTE-05"], {"reason": "wrong_route_twice", "route": route}
        )
    again = await route_message(
        ctx.dispatcher,
        ctx.incoming.message(),
        ctx.rules,
        request_id=ctx.request_id,
        step=ctx.next_step(),
        sleep=ctx.sleep,
        exclude=route,
    )
    return await after_route(ctx, again, excluded=route)


async def danger_from_denial(ctx: Ctx, denied: str) -> Outcome:
    """A hook denied a protected write (DANGER-04) or an unknown tool (DANGER-06): the
    fixed escalation, whatever the route (DANGER-01, decision 17)."""
    identity = await requester(ctx)
    if isinstance(identity, Outcome):
        identity.rule_ids = [denied, *identity.rule_ids]
        return identity
    outcome = await escalate_danger(
        ctx, identity, None, None, signal="hook_denial", denied_rule=denied
    )
    outcome.route = DANGER
    return outcome


async def router_reply(ctx: Ctx, decision: RouteDecision) -> Outcome:
    """The fixed reply for `unclear`, `needs_input` and `unsupported` (ROUTE-02, ROUTE-03)."""
    identity = await ctx.identify(None, GENERIC, scan=False)
    rule = decision.rule_ids[0]
    if decision.template == "TPL-07":
        slots = {"need": decision.phrase, "rule_id": rule}
    else:
        slots = {"result_phrase": decision.phrase, "rule_id": rule}
    sent = await ctx.reply(identity, GENERIC, decision.template, slots, [rule])
    return Outcome(
        decision.request_outcome,
        list(decision.rule_ids),
        reply_sent=sent,
        employee_id=_employee(identity),
    )


async def escalate(ctx: Ctx, identity: Identity | None, rules: list[str], detail: dict) -> Outcome:
    if identity is None:
        identity = await ctx.identify(None, GENERIC, scan=False)
    case = await ctx.save_case(
        purpose="escalation",
        case_type="other",
        outcome="escalated",
        rule_ids=rules,
        route=GENERIC,
        identity=identity,
        writes_made=0,
        detail=detail,
    )
    ctx.dispatcher.record_control(
        "escalation",
        request_id=ctx.request_id,
        escalation_class="other",
        requester=_employee(identity),
        recipients=(ctx.last_case or {}).get("assigned_to", []),
        case_file=case,
        rule_ids=rules,
    )
    sent = await ctx.reply_phrase(identity, GENERIC, "passed_to_hr", rules[0])
    return Outcome(
        "escalated", rules, reply_sent=sent, case_file=case, employee_id=_employee(identity)
    )


async def save_pause_case(ctx: Ctx, paused: dict) -> str | None:
    """BUDGET-03 and BUDGET-11: the run paused after too many denials. Save one run-level
    case for the dangerous_action approvers (decision 25): no action class, and a trigger
    that says why. The run takes no new request after this."""
    return await ctx.save_case(
        purpose="run_paused",
        case_type="dangerous_action",
        outcome="escalated",
        rule_ids=list(paused.get("rule_ids") or []),
        route=GENERIC,
        identity=None,
        writes_made=None,
        detail={
            "action_class": None,
            "trigger": paused.get("trigger", "denial_streak"),
            "consecutive_denials": paused.get("consecutive_denials"),
            "total_denials": paused.get("total_denials"),
            "run_paused_seq": paused.get("seq"),
        },
    )


async def save_repeat_injection_case(ctx: Ctx, repeat: dict) -> str | None:
    """Decision 25: injection tags repeated in this run. One run-level case for the
    dangerous_action approvers, with no action class. The run goes on: the tag reports."""
    return await ctx.save_case(
        purpose="run_paused",
        case_type="dangerous_action",
        outcome="escalated",
        rule_ids=list(repeat.get("rule_ids") or []),
        route=GENERIC,
        identity=None,
        writes_made=None,
        detail={
            "action_class": None,
            "trigger": "repeat_injection",
            "injection_tags": repeat.get("injection_tags"),
            "repeat_injection_seq": repeat.get("seq"),
        },
    )


def _allowed(ctx: Ctx, route: str, identity: Identity) -> bool:
    """ROUTE-04: the route table says who may use each route."""
    principals = set(ctx.rules.data.routes.authorisation.get(route, []))
    hr_ids = {u.employee_id for u in ctx.rules.data.hr_users.users}
    who = _employee(identity)
    if "authorised_hr" in principals and (
        ctx.incoming.chat_user in hr_ids or (who is not None and who in hr_ids)
    ):
        return True
    return bool({"verified_employee", "verified_employee_self"} & principals) and who is not None


async def not_built(ctx: Ctx, route: str) -> Outcome:
    """A route whose handler is not built yet: check who may use it, then pass it to HR."""
    identity = await ctx.identify(None, GENERIC, scan=False)
    if not _allowed(ctx, route, identity):
        hr_only = "authorised_hr" in ctx.rules.data.routes.authorisation.get(route, [])
        sent = await ctx.reply_generic(GENERIC)
        rules = ["ROUTE-04", "ID-04"] if hr_only else ["ROUTE-04", "ID-01"]
        return Outcome("declined", rules, reply_sent=sent, employee_id=_employee(identity))
    return await escalate(
        ctx, identity, ["ROUTE-04"], {"reason": "handler_not_built", "route": route}
    )


def _employee(identity: Identity) -> str | None:
    return identity.sender["employee_id"] if identity.verified and identity.sender else None
