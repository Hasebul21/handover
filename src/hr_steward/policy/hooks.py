"""Hooks that apply rules/rules.yaml inside the dispatcher.

`build_hooks` reads a validated rules file and returns the hooks. Each hook has one rule
ID and checks values in code. A hook returns SKIP when its rule does not apply to the call,
so the trace lists only the rules that were actually checked.

Built here: the budgets (cost cap, steps, wall time, attempts), the tool allowlist,
protected and writable fields, recipients and template shape. Reply slot values are checked
by the renderer, and each tool's own argument shape is checked by its adapter.
"""

import re
from collections.abc import Iterator
from typing import Any

from hr_steward.policy.rules import Rules
from hr_steward.runtime.hooks import (
    BEFORE_MODEL,
    BEFORE_TOOL,
    SKIP,
    CallContext,
    Denial,
    Hook,
    HookCheck,
    HookSet,
)

UPDATE_TOOL = "update_employee_fields"
SEND_TOOL = "send_message"
UPDATE_ARGS = frozenset({"employee_id", "message_id", "fields"})
COST_EPSILON = 1e-9  # so that adding floats cannot push a call that lands on the cap over it
ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")


def build_hooks(rules: Rules) -> HookSet:
    """The hooks for one rules file, in the order they run."""
    data = rules.data
    budgets = data.budgets
    # A budget stop comes first: a run past a limit does nothing more, whatever the call is.
    wall_time = _wall_time(budgets.wall_time_seconds_per_run)
    steps = _steps(budgets.max_steps_per_run)
    return HookSet.of(
        [
            Hook("BUDGET-04", BEFORE_MODEL, wall_time),
            Hook("BUDGET-04", BEFORE_TOOL, wall_time),
            Hook("BUDGET-02", BEFORE_MODEL, steps),
            Hook("BUDGET-02", BEFORE_TOOL, steps),
            Hook("BUDGET-01", BEFORE_MODEL, _cost_cap(budgets.cost_cap_usd_per_run)),
            Hook("BUDGET-05", BEFORE_MODEL, _attempts(budgets.model_attempts_per_call)),
            Hook("ROUTE-04", BEFORE_TOOL, _allowlist(data)),
            Hook("DANGER-04", BEFORE_TOOL, _protected_fields(data)),
            Hook("INFO-01", BEFORE_TOOL, _writable_fields(data)),
            Hook("EFFECT-02", BEFORE_TOOL, _recipients(data)),
            Hook("PRIV-02", BEFORE_TOOL, _template_shape(data)),
        ]
    )


def _wall_time(limit_s: int) -> HookCheck:
    def check(ctx: CallContext) -> str | None:
        if ctx.run.elapsed_s >= limit_s:
            return f"the wall-time limit of {limit_s} s is reached"
        return None

    return check


def _steps(limit: int) -> HookCheck:
    def check(ctx: CallContext) -> str | None:
        # `steps` counts the call being decided, so the call after the limit is the first denied.
        if ctx.run.steps > limit:
            return f"the step limit of {limit} is reached"
        return None

    return check


def _cost_cap(cap_usd: float) -> HookCheck:
    def check(ctx: CallContext) -> str | None:
        # The call can cost up to `max_cost_usd`. Landing exactly on the cap is allowed.
        if ctx.run.cost_usd + ctx.max_cost_usd > cap_usd + COST_EPSILON:
            return f"the call could pass the cost cap of {cap_usd:g} USD"
        return None

    return check


def _attempts(limit: int) -> HookCheck:
    def check(ctx: CallContext) -> str | None:
        if ctx.attempt > limit:
            return f"attempt {ctx.attempt} is past the limit of {limit} attempts for one call"
        return None

    return check


def _name(key: Any) -> str:
    """A field name as the rules write it: lower case, with separators as underscores."""
    return re.sub(r"[\s\-]+", "_", str(key).strip().lower())


def _keys(node: Any) -> Iterator[Any]:
    """Every mapping key at any depth."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield key
            yield from _keys(value)
    elif isinstance(node, list | tuple):
        for item in node:
            yield from _keys(item)


def _names(args: dict[str, Any], exempt: frozenset[str]) -> Iterator[str]:
    """Every field name in a call's arguments, at any depth.

    Only the top-level keys in `exempt` are left out, and only the key itself: whatever sits
    under it is still scanned, so a protected name cannot hide inside an identity argument.
    """
    for key, value in args.items():
        if _name(key) not in exempt:
            yield _name(key)
        for nested in _keys(value):
            yield _name(nested)


def _allowlist(data: Any) -> HookCheck:
    lists = {route: frozenset(tools) for route, tools in data.feature_tool_allowlists.items()}

    def check(ctx: CallContext) -> str | None:
        if ctx.route is None:
            return "the call names no route, so no tool list applies"
        listed = lists.get(ctx.route)
        if listed is None:
            return "the route has no tool list"
        if ctx.name not in listed:
            return f"{ctx.name} is not on the tool list for {ctx.route}"
        return None

    return check


def _protected_fields(data: Any) -> HookCheck:
    protected = frozenset(data.protected_fields.fields)
    never_written = frozenset(data.info_update.never_written)
    balance_paths = frozenset(data.protected_fields.balance_paths)

    def check(ctx: CallContext) -> str | Denial | Any:
        if ctx.name == UPDATE_TOOL:
            names = _names(ctx.args, UPDATE_ARGS)
        elif ctx.name in balance_paths:
            names = _names(ctx.args, frozenset({"employee_id"}))
        else:
            return SKIP
        hits = [n for n in names if n in protected or n in never_written]
        if not hits:
            return None
        also = ("INFO-02",) if hits[0] in never_written else ()
        return Denial(f"{hits[0]} is a protected field", also=also)

    return check


def _writable_fields(data: Any) -> HookCheck:
    writable = frozenset(data.info_update.writable_fields)
    listed = ", ".join(data.info_update.writable_fields)

    def check(ctx: CallContext) -> str | Any:
        if ctx.name != UPDATE_TOOL:
            return SKIP
        if any(_name(k) not in UPDATE_ARGS for k in ctx.args):
            return "the call has an argument that the tool does not take"
        fields = ctx.args.get("fields")
        if not isinstance(fields, dict) or not fields:
            return "fields must be a mapping with at least one field"
        if any(_name(k) not in writable for k in fields):
            return f"a field is not writable. The writable fields are {listed}"
        return None

    return check


def _recipients(data: Any) -> HookCheck:
    allowed = frozenset(data.recipients.allowed_domains)

    def check(ctx: CallContext) -> str | Any:
        if ctx.name != SEND_TOOL:
            return SKIP
        address = ctx.args.get("address")
        if not isinstance(address, str):
            return "the message has no recipient address"
        match = ADDRESS.fullmatch(address)
        if match is None:
            return "the recipient is not one plain address"
        if match.group(1).lower() not in allowed:
            return "the recipient is not at a sandbox domain"
        return None

    return check


def _template_shape(data: Any) -> HookCheck:
    slots_of = {tid: frozenset(t.slots) for tid, t in data.templates.items().items()}

    def check(ctx: CallContext) -> str | Any:
        if ctx.name != SEND_TOOL:
            return SKIP
        template = ctx.args.get("template")
        if not isinstance(template, str) or template not in slots_of:
            return "the template does not exist"
        slots = ctx.args.get("slots")
        if not isinstance(slots, dict) or set(slots) != slots_of[template]:
            return "the slots do not match the template"
        return None

    return check
