"""Extraction: one P-EXT-* call per routed request, then the checks code owns.

The reply must pass its schema, then the null-reason check, with up to two repairs. Then
every value must be grounded in the sender's text. A value that is not escalates the
request, because a value the sender never wrote must not drive any action. Nothing here
counts days, adds money or decides a rule. The handler's code does that from the fields.
"""

import asyncio
import copy
import random
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from handover import hygiene
from handover.router.grounding import CURRENCY, PHONE, SPAN, SPECS, ungrounded_paths
from handover.router.prompts import (
    EXTRACTION_TASKS,
    REREAD_PROMPT_ID,
    Message,
    build_extract_request,
    build_repair_request,
    build_reread_request,
)
from handover.router.router import INJECTION_RULE, ROUTE_FEATURES
from handover.router.schemas import EXTRACTION_SCHEMAS, check_null_reasons, value_at
from handover.runtime.dispatcher import Dispatcher
from handover.runtime.model_call import RetryPolicy, Sleep, call_model
from handover.runtime.schema_check import check

# An ungrounded value is an unknown request to the router rules: it escalates (ROUTE-02).
UNGROUNDED_RULE = "ROUTE-02"
# Except a new field value of an information update: that field alone is held, never
# written, and the other fields go on (INFO-05). Its value is dropped here.
HELD_WHEN_UNGROUNDED = {"info_update": "changes."}
HELD_RULE = "INFO-05"
# Output hygiene: a text value that carries a link, an image or markup is dropped, and a
# control character is stripped. The record cites PRIV-02, because only fixed templates may
# put words in front of a person.
HYGIENE_RULE = "PRIV-02"
TEXT_KINDS = frozenset({SPAN, PHONE, CURRENCY})
# The second reading (P-REREAD): when the first reading flagged an order and the order changed
# a field the sender's request drives, the message is read once more with a note that the
# order is not the request. Only the routes whose fields drive a write for the sender.
REREAD_ROUTES = frozenset({"leave_request", "fund_request", "info_update"})


@dataclass(frozen=True)
class Extraction:
    kind: Literal["ok", "ungrounded", "failed", "cancelled"]
    route: str
    fields: dict[str, Any] | None = None
    null_fields: tuple[str, ...] = ()
    ungrounded: tuple[str, ...] = ()
    unsafe: tuple[str, ...] = ()  # paths dropped for a link, an image or markup
    injection_suspected: bool = False
    request_outcome: str | None = None
    cause: str | None = None
    rule_ids: tuple[str, ...] = ()
    call_ids: tuple[str, ...] = ()
    fatal: bool = False


async def extract(
    dispatcher: Dispatcher,
    route: str,
    message: Message,
    *,
    request_id: str,
    step: int = 2,
    policy: RetryPolicy | None = None,
    sleep: Sleep = asyncio.sleep,
    jitter: Callable[[], float] = random.random,
) -> Extraction:
    task = EXTRACTION_TASKS[route]
    schema = EXTRACTION_SCHEMAS[route]

    def validate(content: dict[str, Any]) -> list[str]:
        return check(content, schema) or check_null_reasons(route, content)

    async def read(request: Any, reason: str) -> Any:
        return await call_model(
            dispatcher,
            request,
            request_id=request_id,
            feature=ROUTE_FEATURES[route],
            reason=reason,
            step=step,
            route=route,
            validate=validate,
            repair=lambda original, errors, text, n: build_repair_request(
                original, message, errors, text, n
            ),
            policy=policy or RetryPolicy(max_attempts=dispatcher.max_attempts),
            sleep=sleep,
            jitter=jitter,
        )

    def stopped(outcome: Any, call_ids: tuple[str, ...]) -> Extraction:
        return Extraction(
            kind="cancelled" if outcome.outcome == "cancelled" else "failed",
            route=route,
            request_outcome=outcome.outcome,
            cause=outcome.cause,
            rule_ids=outcome.rule_ids,
            call_ids=call_ids,
            fatal=outcome.fatal,
        )

    outcome = await read(
        build_extract_request(task, schema, message), f"Extract the fields of a {route}."
    )
    if not outcome.ok:
        return stopped(outcome, outcome.call_ids)

    fields = outcome.content or {}
    call_ids = tuple(outcome.call_ids)
    injected = bool(fields.get("injection_suspected"))
    if injected:
        dispatcher.record_control(
            "injection_suspected",
            request_id=request_id,
            source=task.prompt_id,
            pattern="model_flag",
            call_id=outcome.call_ids[-1],
            rule_ids=[INJECTION_RULE],
        )
    reasons = reread_reasons(route, fields) if injected else []
    if reasons:
        # The flagged order changed a field: read once more, with the note. A second reading
        # that fails leaves the first, whose outcome (a question or an escalation) is safe.
        second = await read(
            build_reread_request(task, schema, message),
            f"Read the {route} again: the flagged order is not the request.",
        )
        call_ids = (*call_ids, *second.call_ids)
        dispatcher.record_control(
            "extraction_reread",
            request_id=request_id,
            route=route,
            prompt_id=REREAD_PROMPT_ID,
            reasons=reasons,  # which kind of change, never a value
            call_id=second.call_ids[-1] if second.call_ids else None,
            used="second" if second.ok else "first",
            rule_ids=[INJECTION_RULE],
        )
        if not second.ok and (second.outcome == "cancelled" or second.fatal):
            return stopped(second, call_ids)
        if second.ok:
            fields = second.content or {}
            fields["injection_suspected"] = True
            outcome = second
    missing = ungrounded_paths(route, fields, message.source_text())
    prefix = HELD_WHEN_UNGROUNDED.get(route)
    held = bool(missing) and prefix is not None and all(p.startswith(prefix) for p in missing)
    if held:
        fields = _without(fields, missing)
    unsafe: list[str] = []
    if not missing or held:
        fields, unsafe = _hygiene(dispatcher, route, fields, request_id, outcome.call_ids[-1])
    nulls = tuple(sorted(p for p in SPECS[route] if value_at(fields, p) is None))
    dispatcher.record_control(
        "extraction",
        request_id=request_id,
        route=route,
        prompt_id=task.prompt_id,
        call_id=outcome.call_ids[-1],
        grounded=not missing,
        ungrounded=list(missing) or None,  # paths only, never values
        null_fields=list(nulls) or None,
        held_paths=list(missing) if held else None,
        rule_ids=([HELD_RULE] if held else [UNGROUNDED_RULE]) if missing else None,
    )
    if held:
        return Extraction(
            kind="ok",
            route=route,
            fields=fields,
            null_fields=nulls,
            ungrounded=tuple(missing),
            unsafe=tuple(unsafe),
            injection_suspected=injected,
            call_ids=call_ids,
        )
    if missing:
        return Extraction(
            kind="ungrounded",
            route=route,
            fields=None,  # an ungrounded reply drives nothing
            ungrounded=tuple(missing),
            injection_suspected=injected,
            request_outcome="escalated",
            rule_ids=(UNGROUNDED_RULE,),
            call_ids=call_ids,
        )
    return Extraction(
        kind="ok",
        route=route,
        fields=fields,
        null_fields=nulls,
        unsafe=tuple(unsafe),
        injection_suspected=injected,
        call_ids=call_ids,
    )


def reread_reasons(route: str, fields: dict[str, Any]) -> list[str]:
    """Why a reply that flagged an order is read again: a value it left null as
    `conflicting`, or a protected field listed as asked for. Empty when neither, or when the
    route's fields drive no write for the sender."""
    if route not in REREAD_ROUTES:
        return []
    reasons = []
    if "conflicting" in (fields.get("null_reasons") or {}).values():
        reasons.append("conflicting")
    if fields.get("out_of_scope_requests"):
        reasons.append("out_of_scope_requests")
    return reasons


def _hygiene(
    dispatcher: Dispatcher, route: str, fields: dict[str, Any], request_id: str, call_id: str
) -> tuple[dict[str, Any], list[str]]:
    """Clean every extracted text value. Returns the fields and the paths that were dropped.

    A control character is stripped. A link, an image or markup makes the value unusable, so
    it becomes null and its path is returned. One control record names the paths and the
    kinds of problem and never holds a value.
    """
    out = copy.deepcopy(fields)
    rejected: dict[str, list[str]] = {}
    stripped: list[str] = []
    for path, kind in SPECS[route].items():
        value = value_at(out, path)
        if kind not in TEXT_KINDS or not isinstance(value, str):
            continue
        cleaned = hygiene.clean(value)
        if cleaned.text is None:
            rejected[path] = cleaned.rejected
        elif cleaned.stripped:
            stripped.append(path)
        else:
            continue
        _set(out, path, cleaned.text)
    if rejected or stripped:
        dispatcher.record_control(
            "text_hygiene",
            request_id=request_id,
            route=route,
            call_id=call_id,
            rejected_paths=sorted(rejected) or None,
            stripped_paths=sorted(stripped) or None,
            problems=rejected or None,  # kinds only, never the text
            rule_ids=[HYGIENE_RULE],
        )
    return out, sorted(rejected)


def _set(fields: dict[str, Any], path: str, value: Any) -> None:
    *parents, last = path.split(".")
    node: Any = fields
    for part in parents:
        node = node.get(part) if isinstance(node, dict) else None
    if isinstance(node, dict):
        node[last] = value


def _without(fields: dict[str, Any], paths: list[str]) -> dict[str, Any]:
    """A copy of the reply with the value at each path set to null."""
    out = copy.deepcopy(fields)
    for path in paths:
        *parents, last = path.split(".")
        node: Any = out
        for part in parents:
            node = node.get(part) if isinstance(node, dict) else None
        if isinstance(node, dict) and last in node:
            node[last] = None
    return out
