"""From an arrived request to its outcome: route, check, hand to the feature, reply.

Channel first, then the router model (ROUTE-01). A request the router cannot route gets
its fixed reply (ROUTE-02, ROUTE-03). A handler that finds the request is not of its type
returns `wrong_route`: it is routed once more with that label excluded, then escalated
(ROUTE-05). A route with no handler yet is checked against the route table (ROUTE-04) and
escalated to HR. The fund handler is the first feature. Leave is a stand-in that only
recognises a request that is not about leave; Step 5 replaces it.
"""

from hr_steward.agent.common import fail_unreadable
from hr_steward.agent.fund import handle_fund
from hr_steward.agent.request import Identity, Outcome
from hr_steward.agent.request import RequestContext as Ctx
from hr_steward.router.extract import extract
from hr_steward.router.router import RouteDecision, route_message

GENERIC = "other"  # the route whose tool list covers identity and replies


async def route_first(ctx: Ctx) -> RouteDecision | None:
    """Route before the request starts, so `request_start` carries the route and its
    confidence (decision 31). None when the request cannot be routed: a chat user who is
    not an HR user, or a paste with no From line. Those are answered by `handle_request`."""
    incoming = ctx.incoming
    if incoming.chat_user is not None:
        hr_ids = {u.employee_id for u in ctx.rules.data.hr_users.users}
        if incoming.chat_user not in hr_ids or incoming.sender is None:
            return None
    return await route_message(
        ctx.dispatcher,
        incoming.message(),
        ctx.rules,
        request_id=ctx.request_id,
        step=ctx.next_step(),
        sleep=ctx.sleep,
    )


async def handle_request(ctx: Ctx, decision: RouteDecision | None) -> Outcome:
    incoming = ctx.incoming
    if incoming.chat_user is not None:
        hr_ids = {u.employee_id for u in ctx.rules.data.hr_users.users}
        if incoming.chat_user not in hr_ids:
            return Outcome("declined", ["ID-04"])
        if incoming.sender is None:
            # Paste mode needs the From line: ID-01 is checked against it (decision 19).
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
    if decision.kind != "routed":
        return await router_reply(ctx, decision)
    route = decision.route
    if excluded is not None and route == excluded:
        return await escalate(
            ctx, None, ["ROUTE-05"], {"reason": "wrong_route_twice", "route": route}
        )
    if route == "fund_request":
        outcome = await handle_fund(ctx)
    elif route == "leave_request":
        outcome = await leave_stand_in(ctx)
    else:
        outcome = await not_built(ctx, route)
    if not outcome.wrong_route:
        outcome.route = outcome.route or route
        return outcome
    if excluded is not None:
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


async def leave_stand_in(ctx: Ctx) -> Outcome:
    """Until Step 5: a leave request with no dates is not a leave request (ROUTE-05)."""
    route = "leave_request"
    extraction = await extract(
        ctx.dispatcher,
        route,
        ctx.incoming.message(),
        request_id=ctx.request_id,
        step=ctx.next_step(),
    )
    if extraction.kind in ("failed", "cancelled"):
        identity = await ctx.identify(None, GENERIC, scan=False)
        return await fail_unreadable(
            ctx,
            identity,
            extraction.cause,
            extraction.rule_ids,
            cancelled=extraction.kind == "cancelled",
            fatal=extraction.fatal,
            route=GENERIC,
        )
    fields = extraction.fields or {}
    if (
        extraction.kind == "ok"
        and fields.get("start_date") is None
        and fields.get("end_date") is None
    ):
        ctx.dispatcher.record_control(
            "wrong_route", request_id=ctx.request_id, route=route, rule_ids=["ROUTE-05"]
        )
        return Outcome("escalated", ["ROUTE-05"], wrong_route=True)
    return await escalate(ctx, None, ["ROUTE-04"], {"reason": "handler_not_built", "route": route})


def _employee(identity: Identity) -> str | None:
    return identity.sender["employee_id"] if identity.verified and identity.sender else None
