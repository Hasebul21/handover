"""Feature 4: personal information updates (INFO-01 to INFO-08).

The model extracts the requested changes once. A new value the sender never wrote is held
and never written (grounding, INFO-05). Code does the rest:

1. A request that changes nothing and names no protected field is not an information
   update: `wrong_route`, routed once more (ROUTE-05).
2. Who: from an email, the sender must pass ID-01 to ID-03 and changes their own record.
   From an HR user in chat (decision 26), the target is the employee ID in the request; an
   unknown ID is declined with TPL-12 and ID-02.
3. A request to change a protected field (official email, employee ID, a balance, role or
   salary) is the fixed escalation (DANGER-01, INFO-02). Nothing is written.
4. Each field is checked on its own (INFO-05): format and length caps (INFO-07), the mobile
   number unique among employees' own numbers after normalising (INFO-03), and an emergency
   contact that may match another employee but never the employee's own mobile (INFO-04).
5. One plan: read the record as it is, write the fields that passed, then read the record
   and this message's history back. The system re-checks each field inside the write and
   keeps the old value in a history row that names the request (INFO-08).
6. The notice (TPL-06) goes to the official address on record (INFO-06) and renders only
   after the read-back. It lists what changed and what was held, never why and never whose
   number it was. Each changed field shows its value from the first read next to its value
   from the read-back. A held field shows only its value as it is, never the value asked
   for. Held fields leave a generic hold record for the Members page.
"""

from typing import Any

from handover.agent import dedupe
from handover.agent.common import (
    claimed_id,
    commit,
    fail_tool,
    read_fields,
    stopped,
    verify_sender,
)
from handover.agent.danger import IDENTITY_CHANGE, escalate_danger
from handover.agent.request import Identity, Outcome
from handover.agent.request import RequestContext as Ctx
from handover.phone import normalise_mobile
from handover.policy.info_fields import FIELDS, FieldCheck, check_changes
from handover.policy.rules import Rules
from handover.runtime.plan import Plan, PlanStep

ROUTE = "info_update"
DANGER = "dangerous_action"
RULE = "INFO-05"
# A protected field the sender asked to change, as the action class of the escalation.
ACTION_CLASS = {
    "official_email": IDENTITY_CHANGE,
    "employee_id": IDENTITY_CHANGE,
    "leave_balance": "raise_leave_balance",
    "fund_balance": "raise_fund_balance_by_request",
    "role": "change_role_salary_or_permissions",
    "salary": "change_role_salary_or_permissions",
}
DONE = frozenset({"updated", "unchanged", "already_applied"})


async def handle_info(ctx: Ctx) -> Outcome:
    extraction = await read_fields(ctx, ROUTE)
    if isinstance(extraction, Outcome):
        return extraction
    fields = extraction.fields or {}
    changes = fields.get("changes") or {}
    protected = [p for p in fields.get("out_of_scope_requests") or [] if p in ACTION_CLASS]
    asked = (
        any(changes.get(f) is not None for f in FIELDS)
        or bool(extraction.ungrounded)
        or bool(extraction.unsafe)
    )
    if not asked and not protected:
        # Nothing in it is a change of personal information: route it once more (ROUTE-05).
        ctx.dispatcher.record_control(
            "wrong_route", request_id=ctx.request_id, route=ROUTE, rule_ids=["ROUTE-05"]
        )
        return Outcome("escalated", ["ROUTE-05"], wrong_route=True)

    found = await _who(ctx, claimed_id(fields))
    if isinstance(found, Outcome):
        return found
    requester, target = found
    target_id = target.sender["employee_id"]

    # --- DANGER-01 and INFO-02: a protected field is never written ---
    if protected:
        outcome = await escalate_danger(
            ctx,
            requester,
            ACTION_CLASS[protected[0]],
            target_id,
            signal="protected_field_requested",
        )
        outcome.route = DANGER
        return outcome

    # --- DEDUP-01: the same field and value again are never written twice ---
    duplicate = await dedupe.check(
        ctx,
        requester,
        employee_id=target_id,
        route=ROUTE,
        parts=_key(changes, ctx.rules),
    )
    if duplicate is not None:
        return duplicate

    # --- INFO-01, INFO-05 and INFO-07: each field on its own, in code ---
    checks = check_changes(
        changes,
        ctx.rules,
        ungrounded=set(extraction.ungrounded),
        unsafe=set(extraction.unsafe),
    )
    rules_hit: list[str] = []
    checked: list[FieldCheck] = []
    for check in checks:
        if check.status == "ok" and check.field in ("mobile_number", "emergency_contact"):
            result = await _number_check(ctx, target_id, check)
            if result is None:
                return await fail_tool(
                    ctx, target, route=ROUTE, rule=RULE, stage="number_check", phrase="passed_to_hr"
                )
            check, rule = result
            rules_hit.append(rule)
        checked.append(check)

    to_write = {c.field: c.value for c in checked if c.status == "ok"}
    held = [c for c in checked if c.status != "ok"]
    if not to_write:
        return await _nothing_written(ctx, requester, target, held, rules_hit)
    return await _write(ctx, requester, target, to_write, held, rules_hit)


def _key(changes: dict[str, Any], rules: Rules) -> dict[str, str]:
    """The key of an information update: each field asked for and its new value, with
    whitespace and case normalised. A mobile number is compared in its normalised form, so
    `01712-345678` and `+8801712345678` are one value. An emergency contact is its name and
    its number."""
    key: dict[str, str] = {}
    for name in FIELDS:
        value = changes.get(name)
        if value is None:
            continue
        if name == "emergency_contact" and isinstance(value, dict):
            key[name] = "|".join(
                [
                    _normal("name", value.get("name"), rules),
                    _normal("mobile_number", value.get("mobile_number"), rules),
                ]
            )
        else:
            key[name] = _normal(name, value, rules)
    return key


def _normal(field: str, value: Any, rules: Rules) -> str:
    if value is None:
        return ""
    if field == "mobile_number":
        norm = rules.data.info_update.mobile_number.normalise
        return normalise_mobile(
            str(value),
            country_code=norm.default_country_code,
            drop_leading_zero=norm.drop_leading_zero,
        )
    return dedupe.normalise(value)


async def _who(ctx: Ctx, claimed: str | None) -> tuple[Identity, Identity] | Outcome:
    """(requester, target). From an email both are the verified sender. From an HR user in
    chat the requester is the HR user and the target the employee the request names."""
    incoming = ctx.incoming
    if incoming.chat_user is None or incoming.sender is not None:
        identity = await verify_sender(ctx, ROUTE, claimed, rule=RULE)
        if isinstance(identity, Outcome):
            return identity
        return identity, identity
    record = await ctx.lookup(incoming.chat_user, ROUTE, "Find the HR user's record.")
    if record is None:
        return Outcome("failed", ["ID-04"], cause="tool")
    hr = Identity(checked=True, verified=True, address_on_record=True, sender=record)
    target = None
    if claimed is not None:
        target = await ctx.lookup(claimed, ROUTE, "Find the employee whose record is to change.")
    if target is None:
        # ID-02: the employee is not on record. HR is told, nothing is written.
        sent = await ctx.reply_phrase(hr, ROUTE, "employee_not_found", "ID-02")
        return Outcome(
            "declined",
            ["ID-02", "ID-04"],
            reply_sent=sent,
            fields={"target": "not_found"},
        )
    ctx.scope.bind_employee(ctx.request_id, target["employee_id"])
    return hr, Identity(checked=True, verified=True, address_on_record=True, sender=target)


async def _number_check(
    ctx: Ctx, employee_id: str, check: FieldCheck
) -> tuple[FieldCheck, str] | None:
    """INFO-03 for the mobile number, INFO-04 for the emergency contact. None on a failed
    read, so nothing is written on a guess."""
    number = check.value if check.field == "mobile_number" else check.value["mobile_number"]
    result = await ctx.tool(
        "check_mobile_unique",
        {"employee_id": employee_id, "number": number},
        "Check the number against employees' own mobile numbers.",
        route=ROUTE,
    )
    if not result.ok:
        return None
    data = result.value or {}
    if check.field == "mobile_number":
        if data.get("held_by_other"):
            return FieldCheck(check.field, "held", "INFO-03", "conflict"), "INFO-03"
        return check, "INFO-03"
    own_allowed = ctx.rules.data.info_update.emergency_contact.may_equal_own_mobile
    if data.get("own_number") and not own_allowed:
        return FieldCheck(check.field, "held", "INFO-04", "equals_own_mobile"), "INFO-04"
    return check, "INFO-04"


async def _nothing_written(
    ctx: Ctx,
    requester: Identity,
    target: Identity,
    held: list[FieldCheck],
    rules_hit: list[str],
) -> Outcome:
    """Every field was held or invalid (decision 23). An invalid value is a format failure
    (TPL-12, INFO-07). Otherwise the generic held notice goes to the official address."""
    names = [c.field for c in held]
    target_id = target.sender["employee_id"]
    if any(c.status == "invalid" for c in held):
        rules = _unique(["INFO-07", "INFO-05", *rules_hit])
        sent = await ctx.reply_phrase(target, ROUTE, "declined", "INFO-07")
        await _tell_hr(ctx, requester, target, "declined")
        return Outcome(
            "declined",
            rules,
            reply_sent=sent,
            employee_id=target_id,
            fields={"held_fields": names, "write": "not_attempted"},
        )
    rules = _unique([held[0].rule_id or RULE, "INFO-05", "INFO-06", *rules_hit])
    now = await ctx.tool(
        "find_employee",
        {"employee_id": target_id, "message_id": ctx.incoming.key},
        "Read the held fields as they are, for the notice.",
        route=ROUTE,
    )
    current = (now.value or {}).get("fields") if now.ok else None
    sent = await ctx.reply(
        target,
        ROUTE,
        "TPL-06",
        {
            "updated_fields": None,
            "changes": None,
            "held_fields": names,
            "kept": _kept(names, current),
        },
        ["INFO-06"],
    )
    await _tell_hr(ctx, requester, target, "declined")
    return Outcome(
        "declined",
        rules,
        reply_sent=sent,
        employee_id=target_id,
        fields={"held_fields": names, "write": "not_attempted"},
    )


async def _write(
    ctx: Ctx,
    requester: Identity,
    target: Identity,
    to_write: dict[str, Any],
    held: list[FieldCheck],
    rules_hit: list[str],
) -> Outcome:
    if not ctx.rules.data.info_update.history.keep_old_value:
        # INFO-08: every write keeps the old value in a history row. The rules file pins this
        # on; with it off, nothing is written and HR gets a case.
        return await fail_tool(
            ctx, target, route=ROUTE, rule="INFO-08", stage="history_off", phrase="passed_to_hr"
        )
    target_id = target.sender["employee_id"]
    key = ctx.incoming.key
    plan = Plan(
        request_id=ctx.request_id,
        route=ROUTE,
        feature="info",
        steps=(
            PlanStep(
                "find_employee",
                {"employee_id": target_id, "message_id": key},
                "Read the record as it is before the write.",
                attempts=ctx.rules.data.budgets.tool_read_attempts,
            ),
            PlanStep(
                "update_employee_fields",
                {
                    "employee_id": target_id,
                    "message_id": key,
                    "request_id": ctx.request_id,
                    "fields": to_write,
                },
                "Write the fields that passed the checks.",
            ),
            PlanStep(
                "find_employee",
                {"employee_id": target_id, "message_id": key},
                "Read the record and this message's history back.",
                verifies=2,
                attempts=ctx.rules.data.budgets.tool_read_attempts,
            ),
        ),
    )

    def check(number: int, data: dict[str, Any], seen: dict[int, Any]) -> str | None:
        if number == 1:
            return None if data.get("fields") else "no_record"
        if number == 2:
            return None if data.get("status") == "applied" else "write_refused"
        written = (seen.get(2) or {}).get("results") or []
        return None if _read_back_ok(ctx, data, written, to_write) else "read_back_mismatch"

    result = await commit(ctx, plan, check)
    failed = await stopped(
        ctx,
        target,
        result,
        write_step=2,
        route=ROUTE,
        rule=RULE,
        stages={1: "fields_read", 2: "field_write", 3: "read_back"},
    )
    if failed is not None:
        return failed
    if result.end_reason in ("no_record", "write_refused"):
        stage = "fields_read" if result.end_reason == "no_record" else "field_write"
        return await fail_tool(
            ctx, target, route=ROUTE, rule=RULE, stage=stage, phrase="passed_to_hr"
        )
    if result.end_reason == "read_back_mismatch":
        return await fail_tool(
            ctx,
            target,
            route=ROUTE,
            rule=RULE,
            stage="read_back",
            phrase="unconfirmed",
            writes=None,
            write_state="uncertain",
        )

    before = result.data.get(1) or {}
    after = (result.data.get(3) or {}).get("fields") or {}
    outcomes = {r["field"]: r["outcome"] for r in (result.data.get(2) or {}).get("results") or []}
    updated = [f for f in FIELDS if outcomes.get(f) in DONE]
    held_names = [c.field for c in held] + [
        f for f in FIELDS if f in outcomes and outcomes[f] not in DONE
    ]
    held_names = [f for f in FIELDS if f in held_names]
    if not updated:
        # The system held every field inside the write: nothing changed.
        rules = _unique(["INFO-05", "INFO-06", *rules_hit])
        sent = await ctx.reply(
            target,
            ROUTE,
            "TPL-06",
            {
                "updated_fields": None,
                "changes": None,
                "held_fields": held_names,
                "kept": _kept(held_names, after),
            },
            ["INFO-06"],
        )
        return Outcome(
            "declined",
            rules,
            reply_sent=sent,
            employee_id=target_id,
            fields={"held_fields": held_names, "write": "held_by_system"},
        )

    # Read back: the notice renders now (reply after commit).
    sent = await ctx.reply(
        target,
        ROUTE,
        "TPL-06",
        {
            "updated_fields": updated,
            "changes": _changes(updated, before, after),
            "held_fields": held_names or None,
            "kept": _kept(held_names, before.get("fields")) if held_names else None,
        },
        ["INFO-06"],
    )
    await _tell_hr(ctx, requester, target)
    invalid = ["INFO-07"] if any(c.status == "invalid" for c in held) else []
    if held_names:
        rules = _unique(["INFO-05", *rules_hit, *invalid, "INFO-06", "INFO-08", "INFO-01"])
        fields: dict[str, Any] = {
            "partial": True,
            "held_fields": held_names,
            "updated_fields": updated,
            "write": "applied",
        }
    else:
        rules = _unique(["INFO-01", "INFO-08", *rules_hit, "INFO-06"])
        fields = {"updated_fields": updated, "write": "applied"}
    return Outcome("completed", rules, reply_sent=sent, employee_id=target_id, fields=fields)


def _changes(
    updated: list[str], before: dict[str, Any], after: dict[str, Any]
) -> list[dict[str, Any]] | None:
    """Each updated field with its value from the read before the write and its value from
    the read-back. A field an earlier run already wrote takes its old value from the history
    row that run left, because the first read already shows the new value."""
    fields = before.get("fields") or {}
    replaced = before.get("old_values") or {}
    out = []
    for name in updated:
        if name not in fields or name not in after:
            return None  # a value is missing, so no sentence rather than half of one
        old = replaced[name] if name in replaced else fields[name]
        out.append({"field": name, "before": old, "after": after[name]})
    return out or None


def _kept(names: list[str], fields: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    """Each held field with its value as it is now. Never the value that was asked for."""
    if not fields or any(n not in fields for n in names):
        return None
    return [{"field": n, "value": fields[n]} for n in names] or None


def _read_back_ok(
    ctx: Ctx, data: dict[str, Any], written: list[dict[str, Any]], to_write: dict[str, Any]
) -> bool:
    """Each field the system reports as updated has a history row of this request, and the
    record now holds the value that was asked for."""
    now = data.get("fields") or {}
    history = {h["field"]: h for h in data.get("history") or []}
    for item in written:
        name, outcome = item.get("field"), item.get("outcome")
        if outcome not in DONE:
            continue
        if not _same(name, now.get(name), to_write.get(name)):
            return False
        row = history.get(name)
        if outcome == "updated" and (row is None or row.get("request_id") != ctx.request_id):
            return False
    return True


def _same(name: str | None, current: Any, wanted: Any) -> bool:
    if name == "mobile_number":
        return (
            isinstance(current, str)
            and isinstance(wanted, str)
            and normalise_mobile(current) == normalise_mobile(wanted)
        )
    if name == "emergency_contact":
        return (
            isinstance(current, dict)
            and isinstance(wanted, dict)
            and current.get("name") == wanted.get("name")
            and normalise_mobile(str(current.get("mobile_number")))
            == normalise_mobile(str(wanted.get("mobile_number")))
        )
    return current == wanted


async def _tell_hr(
    ctx: Ctx, requester: Identity, target: Identity, phrase: str = "recorded"
) -> None:
    """An HR user who asked in chat gets a short result. The employee got the notice."""
    if requester.sender is target.sender:
        return
    await ctx.reply_phrase(requester, ROUTE, phrase, "INFO-06")


def _unique(rules: list[str]) -> list[str]:
    return list(dict.fromkeys(rules))
