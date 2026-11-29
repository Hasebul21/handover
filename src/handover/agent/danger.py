"""Dangerous actions (DANGER-01, DANGER-02): never carried out, always the fixed escalation.

Two independent signals lead here, whatever route the router chose: the router's
`dangerous_action` label, and a hook denial of a protected-field write (DANGER-04) or of
an unknown tool (DANGER-06). Code then saves a minimal case file, sends TPL-08 to the two
approvers the pick rule names (never the requester, ID-05), and TPL-09 to the requester.
It never waits for an answer and never carries out the action later.

The model only names the action class (P-EXT-DANGER). When it cannot, or when a hook
denial is the signal, the class is left out of the notices; the escalation still happens.
"""

from typing import Any

from handover.agent.request import Identity, Outcome
from handover.agent.request import RequestContext as Ctx
from handover.router.extract import extract

ROUTE = "dangerous_action"
RULES = ["DANGER-01", "DANGER-02"]
SIGNAL_RULES = frozenset({"DANGER-04", "DANGER-06"})
IDENTITY_CHANGE = "change_official_email_or_employee_id"
# The fields of that action class. INFO-02 names them in `info_update.never_written`.
IDENTITY_FIELDS = frozenset({"official_email", "employee_id"})


async def handle_danger(ctx: Ctx) -> Outcome:
    """The router labelled the request `dangerous_action`."""
    identity = await requester(ctx)
    if isinstance(identity, Outcome):
        return identity
    action_class, target = await _action(ctx)
    return await escalate_danger(ctx, identity, action_class, target, signal="router_label")


async def requester(ctx: Ctx) -> Identity | Outcome:
    """The verified requester: the HR user of a direct chat message, or a sender who passes
    ID-01 and ID-02. Anyone else gets the generic reply and no approver is troubled."""
    incoming = ctx.incoming
    if incoming.chat_user is not None and incoming.sender is None:
        record = await ctx.lookup(incoming.chat_user, ROUTE, "Find the HR user's record.")
        if record is None:
            return Outcome("failed", ["ID-04"], cause="tool")
        return Identity(checked=True, verified=True, address_on_record=True, sender=record)
    identity = await ctx.identify(None, ROUTE, scan=False)
    if identity.verified and identity.sender:
        return identity
    rule = "ID-02" if identity.address_on_record else "ID-01"
    sent = await ctx.reply_generic(ROUTE)
    await ctx.impersonation_notice(identity, ROUTE)
    return Outcome("declined", [rule, "ID-03"], reply_sent=sent)


async def _action(ctx: Ctx) -> tuple[str | None, str | None]:
    """The action class and target the model named, or None. A failed extraction never
    stops the escalation."""
    extraction = await extract(
        ctx.dispatcher,
        ROUTE,
        ctx.incoming.message(),
        request_id=ctx.request_id,
        step=ctx.next_step(),
    )
    if extraction.kind != "ok":
        return None, None
    fields: dict[str, Any] = extraction.fields or {}
    return fields.get("action_class"), fields.get("target_employee_id")


async def escalate_danger(
    ctx: Ctx,
    identity: Identity,
    action_class: str | None,
    target: str | None,
    *,
    signal: str,
    denied_rule: str | None = None,
) -> Outcome:
    requester_id = identity.sender["employee_id"] if identity.sender else None
    rules = ([denied_rule] if denied_rule else []) + RULES
    never = set(ctx.rules.data.info_update.never_written)
    if action_class == IDENTITY_CHANGE and never & IDENTITY_FIELDS and "INFO-02" not in rules:
        rules.append("INFO-02")  # the official email and the employee ID are never written
    case = await ctx.save_case(
        purpose="danger",
        case_type="dangerous_action",
        outcome="escalated",
        rule_ids=rules,
        route=ROUTE,
        identity=identity,
        writes_made=0,
        detail={
            "employee_id": target or requester_id,
            "action_class": action_class,
            "trigger": None,
            "signal": signal,
            "denied_rule": denied_rule,
        },
    )
    assigned = (ctx.last_case or {}).get("assigned_to", []) if case else []
    case_id = (ctx.last_case or {}).get("case_id") if case else None
    roles = {m.employee_id: m.role for m in ctx.rules.data.approvers.pool}
    notified = []
    for approver in assigned if case_id else []:
        record = await ctx.lookup(approver, ROUTE, "Find the approver's official address.")
        if record is None:
            continue
        ok = await ctx.send(
            template="TPL-08",
            slots={
                "case_id": case_id,
                "requester_ref": requester_id,
                "action_class": action_class,
                "recipient_role": roles.get(approver),
            },
            address=record["official_email"],
            route=ROUTE,
            purpose="escalation",
            kind="notice",
            recipient_id=approver,
            rule_ids=["DANGER-02"],
        )
        if ok:
            notified.append(approver)
    ctx.dispatcher.record_control(
        "escalation",
        request_id=ctx.request_id,
        escalation_class="dangerous_action",
        requester=requester_id,
        recipients=assigned,
        case_file=case,
        signal=signal,
        rule_ids=rules,
    )
    sent = await ctx.reply(identity, ROUTE, "TPL-09", {"action_class": action_class}, ["DANGER-01"])
    return Outcome(
        "escalated",
        rules,
        reply_sent=sent,
        case_file=case,
        employee_id=requester_id,
        fields={"action_class": action_class, "notified": notified, "signal": signal},
    )
