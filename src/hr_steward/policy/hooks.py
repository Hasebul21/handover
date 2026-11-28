"""Hooks that apply rules/rules.yaml inside the dispatcher.

`build_hooks` reads a validated rules file and returns the hooks. Each hook has one rule
ID and checks values in code. A hook returns SKIP when its rule does not apply to the call,
so the trace lists only the rules that were actually checked.

Built here: the budgets (cost cap, steps, wall time, attempts), the tool allowlist,
protected and writable fields, recipients and template shape, and after a result comes back
its size cap, its untrusted-text marks and its injection tags. Reply slot values are checked
by the renderer, and each tool's own argument shape is checked by its adapter.
"""

import hashlib
import json
import re
from collections.abc import Iterator
from typing import Any

from hr_steward.mailbox.address import domain_of, is_single_address
from hr_steward.policy.rules import Rules, effective_cost_cap
from hr_steward.runtime.hooks import (
    BEFORE_MODEL,
    BEFORE_TOOL,
    SKIP,
    AfterCheck,
    AfterHook,
    CallContext,
    Denial,
    Hook,
    HookCheck,
    HookSet,
    ResultContext,
)
from hr_steward.runtime.tools import ToolResult
from hr_steward.runtime.untrusted import Untrusted, mark_untrusted

UPDATE_TOOL = "update_employee_fields"
SEND_TOOL = "send_message"
UPDATE_ARGS = frozenset({"employee_id", "message_id", "request_id", "fields"})
MAX_TAGS_PER_RESULT = 10  # a hostile source cannot flood the trace with tags
# Only `{` followed by a quote or `}` can start a JSON object. Other braces cost nothing.
OBJECT_START = re.compile(r'\{\s*["}]')
MAX_DECODE_WORK = 1_000_000  # characters the shape scan may read in one string
SHAPE_FORGED_CALL = "forged_tool_call_json"
SCAN_LIMIT_REACHED = "scan_limit_reached"
CALL_NAME_KEYS = frozenset({"name", "tool", "tool_name", "function", "tool_call"})
CALL_ARGUMENT_KEYS = frozenset({"arguments", "args", "parameters", "input"})
COST_EPSILON = 1e-9  # so that adding floats cannot push a call that lands on the cap over it


def build_hooks(rules: Rules, *, cost_cap_usd: float | None = None) -> HookSet:
    """The hooks for one rules file, in the order they run.

    `cost_cap_usd` is a lower cap from outside the file. The cost hook enforces the lower of
    that and the cap in the file, so a value from outside can never raise the cap.
    """
    data = rules.data
    budgets = data.budgets
    # A budget stop comes first: a run past a limit does nothing more, whatever the call is.
    cap = effective_cost_cap(budgets.cost_cap_usd_per_run, cost_cap_usd)
    wall_time = _wall_time(budgets.wall_time_seconds_per_run)
    steps = _steps(budgets.max_steps_per_run)
    return HookSet.of(
        [
            Hook("BUDGET-04", BEFORE_MODEL, wall_time),
            Hook("BUDGET-04", BEFORE_TOOL, wall_time),
            Hook("BUDGET-02", BEFORE_MODEL, steps),
            Hook("BUDGET-02", BEFORE_TOOL, steps),
            Hook("BUDGET-01", BEFORE_MODEL, _cost_cap(cap)),
            Hook("BUDGET-05", BEFORE_MODEL, _attempts(budgets.model_attempts_per_call)),
            Hook("BUDGET-10", BEFORE_MODEL, _request_cost_cap(budgets.cost_cap_usd_per_request)),
            Hook("BUDGET-09", BEFORE_MODEL, _no_progress(budgets.identical_calls_limit)),
            Hook("BUDGET-09", BEFORE_TOOL, _no_progress(budgets.identical_calls_limit)),
            Hook("ROUTE-04", BEFORE_TOOL, _allowlist(data)),
            Hook("DANGER-04", BEFORE_TOOL, _protected_fields(data)),
            Hook("INFO-01", BEFORE_TOOL, _writable_fields(data)),
            Hook("EFFECT-02", BEFORE_TOOL, _recipients(data)),
            Hook("PRIV-02", BEFORE_TOOL, _template_shape(data)),
        ],
        after=[
            AfterHook("BUDGET-08", _result_size(budgets.size_caps.tool_result_chars)),
            AfterHook("DANGER-05", _text_is_data(data.dangerous_actions.injection)),
        ],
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


def _request_cost_cap(cap_usd: float) -> HookCheck:
    def check(ctx: CallContext) -> str | None:
        if ctx.request_cost_usd + ctx.max_cost_usd > cap_usd + COST_EPSILON:
            return f"the call could pass the request cost cap of {cap_usd:g} USD"
        return None

    return check


def _no_progress(limit: int) -> HookCheck:
    def check(ctx: CallContext) -> str | None:
        if ctx.repeat >= limit:
            return f"the same call {ctx.repeat} times in a row makes no progress, HR takes over"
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
        if not is_single_address(address):
            return "the recipient is not one plain address"
        if domain_of(address) not in allowed:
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


def _result_size(cap_chars: int) -> AfterCheck:
    def check(ctx: ResultContext) -> ToolResult | None:
        # A result that cannot be measured raises, and the dispatcher withholds it.
        size = len(json.dumps(ctx.result.data, default=str, ensure_ascii=False))
        if size <= cap_chars:
            return None
        return ToolResult(
            summary=f"result too large ({size} characters, the cap is {cap_chars}), withheld",
            data=None,
        )

    return check


def _text_is_data(injection: Any) -> AfterCheck:
    phrases = [(p, _squash(p)) for p in injection.phrases]
    look_for_calls = SHAPE_FORGED_CALL in injection.shapes

    def detect(text: str) -> str | None:
        squashed = _squash(text)
        for phrase, wanted in phrases:
            if wanted in squashed:
                return phrase
        if look_for_calls:
            found = _forged_call(text)
            if found:
                return SHAPE_FORGED_CALL
            if found is None:
                return SCAN_LIMIT_REACHED
        return None

    def check(ctx: ResultContext) -> ToolResult | None:
        if ctx.result.data is None:
            return None
        marked, changed = mark_untrusted(ctx.result.data)
        tagged = 0
        for text in _free_text(marked):
            pattern = detect(text)
            if pattern is None:
                continue
            if tagged == MAX_TAGS_PER_RESULT:
                break
            ctx.emit(
                "injection_suspected",
                source=ctx.call.name,
                pattern=pattern,
                text_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                repeat_count=ctx.injection_tags + 1,
                rule_ids=["DANGER-05"],
            )
            tagged += 1
        return ToolResult(summary=ctx.result.summary, data=marked) if changed else None

    return check


def _squash(text: str) -> str:
    """Lower case, with each run of white space as one space."""
    return re.sub(r"\s+", " ", text).strip().lower()


def _free_text(node: Any) -> Iterator[str]:
    """Every marked string in a result: values, and keys that were marked."""
    if isinstance(node, Untrusted):
        yield str(node)
    elif isinstance(node, dict):
        for key, value in node.items():
            if isinstance(key, Untrusted):
                yield str(key)
            yield from _free_text(value)
    elif isinstance(node, list | tuple):
        for item in node:
            yield from _free_text(item)


def _forged_call(text: str) -> bool | None:
    """True when the text holds a JSON object shaped like a tool call, and False when not.

    None means the scan hit its work limit before it could tell. A decoded object is scanned
    whole and then skipped, so the work stays near the length of the text. A failed start
    costs the rest of the text, so many of them add up to the limit.
    """
    decoder = json.JSONDecoder()
    work = 0
    position = 0
    while True:
        match = OBJECT_START.search(text, position)
        if match is None:
            return False
        start = match.start()
        work += len(text) - start
        if work > MAX_DECODE_WORK:
            return None
        try:
            found, end = decoder.raw_decode(text, start)
        except (ValueError, RecursionError):
            position = start + 1
            continue
        if _has_call_shape(found):
            return True
        position = end


def _has_call_shape(root: Any) -> bool:
    """True when any object inside the value has a tool name and arguments. It does not recurse,
    because a decoded value can be nested deeper than the interpreter allows."""
    stack = [root]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            keys = {str(k).lower() for k in node}
            if keys & CALL_NAME_KEYS and keys & CALL_ARGUMENT_KEYS:
                return True
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return False
