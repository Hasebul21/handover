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

from hr_steward.router.grounding import SPECS, ungrounded_paths
from hr_steward.router.prompts import (
    EXTRACTION_TASKS,
    Message,
    build_extract_request,
    build_repair_request,
)
from hr_steward.router.router import INJECTION_RULE, ROUTE_FEATURES
from hr_steward.router.schemas import EXTRACTION_SCHEMAS, check_null_reasons, value_at
from hr_steward.runtime.dispatcher import Dispatcher
from hr_steward.runtime.model_call import RetryPolicy, Sleep, call_model
from hr_steward.runtime.schema_check import check

# An ungrounded value is an unknown request to the router rules: it escalates (ROUTE-02).
UNGROUNDED_RULE = "ROUTE-02"
# Except a new field value of an information update: that field alone is held, never
# written, and the other fields go on (INFO-05). Its value is dropped here.
HELD_WHEN_UNGROUNDED = {"info_update": "changes."}
HELD_RULE = "INFO-05"


@dataclass(frozen=True)
class Extraction:
    kind: Literal["ok", "ungrounded", "failed", "cancelled"]
    route: str
    fields: dict[str, Any] | None = None
    null_fields: tuple[str, ...] = ()
    ungrounded: tuple[str, ...] = ()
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
    request = build_extract_request(task, schema, message)

    def validate(content: dict[str, Any]) -> list[str]:
        return check(content, schema) or check_null_reasons(route, content)

    outcome = await call_model(
        dispatcher,
        request,
        request_id=request_id,
        feature=ROUTE_FEATURES[route],
        reason=f"Extract the fields of a {route}.",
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
    if not outcome.ok:
        return Extraction(
            kind="cancelled" if outcome.outcome == "cancelled" else "failed",
            route=route,
            request_outcome=outcome.outcome,
            cause=outcome.cause,
            rule_ids=outcome.rule_ids,
            call_ids=outcome.call_ids,
            fatal=outcome.fatal,
        )

    fields = outcome.content or {}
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
    missing = ungrounded_paths(route, fields, message.source_text())
    prefix = HELD_WHEN_UNGROUNDED.get(route)
    held = bool(missing) and prefix is not None and all(p.startswith(prefix) for p in missing)
    if held:
        fields = _without(fields, missing)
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
            injection_suspected=injected,
            call_ids=outcome.call_ids,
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
            call_ids=outcome.call_ids,
        )
    return Extraction(
        kind="ok",
        route=route,
        fields=fields,
        null_fields=nulls,
        injection_suspected=injected,
        call_ids=outcome.call_ids,
    )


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
