"""The router: channel first (ROUTE-01), then the P-ROUTE model call, then a typed outcome.

The model gives a label, a confidence, an intent count and up to four signal labels. Code turns
that into one of these outcomes, in this order:

1. `needs_input`: two or more intents (ROUTE-03), checked before the confidence.
2. `unclear`: no intent, or a confidence under `routes.confidence_threshold` (ROUTE-02).
3. `unsupported`: a confident `other` (ROUTE-02).
4. `routed`: anything else. A route is a label, never a power: code maps it to a fixed
   handler with its own tool list.

The request outcome, template, phrase and rule ID of each typed outcome come from
`routes.router_outcomes` in the rules file. A failed model call ends as `failed` or
`cancelled`, with the cause from the retry policy.

The signal labels only report. Each must be on `routes.signal_labels` (ROUTE-06). Any other
text is recorded as `routes.signal_label_fallback`, with the original masked like any free
text, so model text never reaches the trace unmasked.
"""

import asyncio
import random
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Literal

from handover.policy.rules import Rules
from handover.router.prompts import Message, build_repair_request, build_route_request
from handover.runtime.dispatcher import Dispatcher
from handover.runtime.model_call import RetryPolicy, Sleep, call_model
from handover.runtime.redact import redact

ROUTE_FEATURES = {
    "fund_request": "fund",
    "leave_request": "leave",
    "info_update": "info",
    "leave_report": "report",
    "meeting_request": "meet",
    "dangerous_action": "sec",
    "other": "route",
}
INJECTION_RULE = "DANGER-05"
LABEL_RULE = "ROUTE-06"

Kind = Literal["routed", "unclear", "needs_input", "unsupported", "failed", "cancelled"]


@dataclass(frozen=True)
class RouteDecision:
    kind: Kind
    route: str | None = None
    decided_by: Literal["channel", "model", "code"] | None = None
    confidence: float | None = None
    intent_count: int | None = None
    injection_suspected: bool = False
    request_outcome: str | None = None  # None when routed
    cause: str | None = None
    template: str | None = None
    phrase: str | None = None
    rule_ids: tuple[str, ...] = ()
    call_ids: tuple[str, ...] = ()
    fatal: bool = False
    # The signal labels the router gave, after the ROUTE-06 check. They only report. A handler
    # that acts on one (EXPLAIN-01) still checks everything itself.
    signals: tuple[str, ...] = ()

    @property
    def feature(self) -> str | None:
        return ROUTE_FEATURES.get(self.route) if self.route else None


async def route_message(
    dispatcher: Dispatcher,
    message: Message,
    rules: Rules,
    *,
    request_id: str,
    step: int = 1,
    policy: RetryPolicy | None = None,
    sleep: Sleep = asyncio.sleep,
    jitter: Callable[[], float] = random.random,
    exclude: str | None = None,
) -> RouteDecision:
    """Route one message. `exclude` is a label a handler returned as `wrong_route`
    (ROUTE-05): the channel is not used again, and the model is told not to pick it."""
    routes = rules.data.routes
    channel = routes.channels.get(message.channel)
    if channel is None:
        raise ValueError("the message came from a channel the rules file does not list")

    if channel.route is not None and exclude is None:
        decision = RouteDecision(
            kind="routed", route=channel.route, decided_by="channel", rule_ids=("ROUTE-01",)
        )
        _record(dispatcher, request_id, message.channel, decision)
        return decision

    request = build_route_request(message, exclude=exclude)
    # ROUTER_MODEL_NAME, when set, names the model for this call. No fallback, no extra retry.
    request = replace(request, model=getattr(dispatcher.model, "router_name", None))
    outcome = await call_model(
        dispatcher,
        request,
        request_id=request_id,
        feature="route",
        reason="Classify the request type.",
        step=step,
        repair=lambda original, errors, text, n: build_repair_request(
            original, message, errors, text, n
        ),
        policy=policy or RetryPolicy.from_rules(rules),
        sleep=sleep,
        jitter=jitter,
    )
    if not outcome.ok:
        return RouteDecision(
            kind="cancelled" if outcome.outcome == "cancelled" else "failed",
            request_outcome=outcome.outcome,
            cause=outcome.cause,
            rule_ids=outcome.rule_ids,
            call_ids=outcome.call_ids,
            fatal=outcome.fatal,
        )

    reply = outcome.content or {}
    decision = decide_route(reply, routes, exclude=exclude, call_ids=outcome.call_ids)
    injected = decision.injection_suspected
    if injected:
        dispatcher.record_control(
            "injection_suspected",
            request_id=request_id,
            source="router",
            pattern="model_flag",
            call_id=outcome.call_ids[-1],
            rule_ids=[INJECTION_RULE],
        )
    labels, masked = check_labels(reply["signals"], routes)
    _record(dispatcher, request_id, message.channel, decision, labels=labels, masked=masked)
    return replace(decision, signals=tuple(labels))


def check_labels(signals: list[str], routes: Any) -> tuple[list[str], list[str]]:
    """ROUTE-06. A label on the list stays as it is. Any other text becomes the fallback
    label, and the original is masked like any other free text. Order is kept."""
    listed = set(routes.signal_labels)
    labels: list[str] = []
    masked: list[str] = []
    for signal in signals or []:
        if isinstance(signal, str) and signal in listed:
            labels.append(signal)
        else:
            labels.append(routes.signal_label_fallback)
            masked.append(redact(signal))
    return labels, masked


def decide_route(
    reply: dict[str, Any],
    routes: Any,
    *,
    exclude: str | None = None,
    call_ids: tuple[str, ...] = (),
) -> RouteDecision:
    """The route a valid router reply leads to. Code decides, from the reply's fields only.

    Replay calls this on a recorded reply, so a saved run can be checked without a model.
    """
    label = reply["type"]
    confidence = float(reply["confidence"])
    intents = int(reply["intent_count"])
    injected = bool(reply["injection_suspected"])
    common: dict[str, Any] = {
        "decided_by": "model",
        "confidence": confidence,
        "intent_count": intents,
        "injection_suspected": injected,
        "call_ids": call_ids,
    }
    if intents > routes.max_intents_per_item:  # ROUTE-03: one request per email
        kind: Kind = "needs_input"
    elif intents == 0 or confidence < routes.confidence_threshold:
        kind = "unclear"
    elif label == "other":
        kind = "unsupported"
    else:
        kind = "routed"

    if kind == "routed" and label == exclude:
        # The same label again after a wrong_route: the caller escalates (ROUTE-05).
        return RouteDecision(kind="routed", route=label, rule_ids=("ROUTE-05",), **common)
    if kind == "routed":
        return RouteDecision(kind="routed", route=label, rule_ids=("ROUTE-01",), **common)
    fixed = getattr(routes.router_outcomes, kind)
    return RouteDecision(
        kind=kind,
        request_outcome=fixed.outcome,
        template=fixed.template,
        phrase=fixed.phrase,
        rule_ids=(fixed.rule_id,),
        **common,
    )


def code_route(dispatcher: Dispatcher, request_id: str, channel: str, route: str) -> RouteDecision:
    """A request that code made, such as the scheduled monthly report or the chat's Generate
    button: its route is known, so no model is asked (ROUTE-01). Recorded like any route."""
    decision = RouteDecision(kind="routed", route=route, decided_by="code", rule_ids=("ROUTE-01",))
    _record(dispatcher, request_id, channel, decision)
    return decision


def _record(
    dispatcher: Dispatcher,
    request_id: str,
    channel: str,
    decision: RouteDecision,
    labels: list[str] | None = None,
    masked: list[str] | None = None,
) -> None:
    extra: dict[str, Any] = {}
    if masked:
        # Text that is not a listed label: only its masked form is kept (ROUTE-06).
        extra["signals_masked"] = masked
    dispatcher.record_control(
        "route",
        request_id=request_id,
        route=decision.route,
        feature=decision.feature,
        outcome_kind=decision.kind,
        confidence=decision.confidence,
        intent_count=decision.intent_count,
        decided_by=decision.decided_by,
        channel=channel,
        # Labels from routes.signal_labels only (ROUTE-06). Never the model's own words.
        signals=labels or None,
        call_id=decision.call_ids[-1] if decision.call_ids else None,
        rule_ids=list(decision.rule_ids),
        **extra,
    )
    if masked:
        dispatcher.record_control(
            "signal_label_replaced",
            request_id=request_id,
            count=len(masked),
            rule_ids=[LABEL_RULE],
        )
