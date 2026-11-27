"""One model call with its retries and repairs: the model failure table in code.

Every attempt is a separate call through the dispatcher, so each one is checked by the
hooks, traced and counted. A call and its repairs together make at most
`budgets.model_attempts_per_call` attempts (BUDGET-05), and the hook denies any attempt
past it. The SDK never retries on its own.

| Failure                                  | What happens                                  |
|------------------------------------------|-----------------------------------------------|
| timeout, network, provider_5xx, overloaded | retry after a backoff with jitter           |
| rate_limit                               | retry after the wait the provider names       |
| truncated, empty, refused                | one retry; a truncated reply gets twice the limit |
| schema_invalid (not JSON or schema fails) | up to `schema_repair_attempts` repairs        |
| auth, quota, spending_limit              | no retry; the model is unusable for the run   |
| bad_request                              | no retry                                      |
| a denial or a stop                       | no retry; the request fails or is cancelled   |
"""

import asyncio
import json
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any

from hr_steward.policy.rules import Rules
from hr_steward.runtime.dispatcher import CallResult, Dispatcher, Proposal
from hr_steward.runtime.lifecycle import State
from hr_steward.runtime.model import FATAL_CLASSES, ModelError, ModelRequest
from hr_steward.runtime.schema_check import check

TRANSIENT = frozenset({"timeout", "network", "provider_5xx", "overloaded"})
ONE_MORE_TRY = frozenset({"truncated", "empty", "refused"})
NOT_JSON = "$ | not_json"

Validator = Callable[[dict[str, Any]], list[str]]
# Builds the repair request from the first request, the errors, the invalid reply text and
# the repair number (1 or 2). The invalid text goes into the prompt as data, never traced.
RepairBuilder = Callable[[ModelRequest, list[str], str, int], ModelRequest]
Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    repairs: int = 2
    backoff_base_s: float = 0.5
    backoff_cap_s: float = 8.0
    jitter_s: float = 0.25
    rate_limit_default_s: float = 2.0
    rate_limit_cap_s: float = 30.0
    max_tokens_cap: int = 4096

    @classmethod
    def from_rules(cls, rules: Rules) -> "RetryPolicy":
        budgets = rules.data.budgets
        return cls(
            max_attempts=budgets.model_attempts_per_call,
            repairs=budgets.schema_repair_attempts,
        )


@dataclass(frozen=True)
class ModelOutcome:
    """`outcome` and `cause` are None on success. Otherwise they are the request's."""

    content: dict[str, Any] | None
    attempts: int
    call_ids: tuple[str, ...]
    outcome: str | None = None
    cause: str | None = None
    error_class: str | None = None
    rule_ids: tuple[str, ...] = ()
    fatal: bool = False

    @property
    def ok(self) -> bool:
        return self.outcome is None


async def call_model(
    dispatcher: Dispatcher,
    request: ModelRequest,
    *,
    request_id: str,
    feature: str,
    reason: str,
    step: int,
    route: str | None = None,
    validate: Validator | None = None,
    repair: RepairBuilder | None = None,
    policy: RetryPolicy | None = None,
    sleep: Sleep = asyncio.sleep,
    jitter: Callable[[], float] = random.random,
) -> ModelOutcome:
    policy = policy or RetryPolicy(max_attempts=dispatcher.max_attempts)
    validate = validate or _schema_validator(request)
    call_ids: list[str] = []
    current = request
    previous: CallResult | None = None
    backoff_ms: int | None = None
    one_more_used = False
    repairs_used = 0
    last_failure: str | None = None
    last_error: str | None = None

    def fail(cause: str, *, error: str | None = None, fatal: bool = False, rules=()):
        return ModelOutcome(
            content=None,
            attempts=len(call_ids),
            call_ids=tuple(call_ids),
            outcome="failed",
            cause=cause,
            error_class=error,
            rule_ids=tuple(rules),
            fatal=fatal,
        )

    for attempt in range(1, policy.max_attempts + 1):
        linked = previous is not None
        failed_before = linked and previous.state is State.FAILED
        result = await dispatcher.dispatch(
            Proposal.model(
                current,
                reason=reason,
                request_id=request_id,
                step=step,
                feature=feature,
                route=route,
                attempt=attempt,
                retry_of=previous.call_id if failed_before else None,
                parent_call_id=previous.call_id if linked and not failed_before else None,
                backoff_ms=backoff_ms,
            )
        )
        call_ids.append(result.call_id)

        if result.state in (State.DENIED, State.CANCELLED):
            if result.stop:
                return ModelOutcome(
                    content=None,
                    attempts=len(call_ids),
                    call_ids=tuple(call_ids),
                    outcome="cancelled",
                    cause="stop",
                    rule_ids=(result.policy_rule,) if result.policy_rule else (),
                )
            return fail("budget", rules=(result.policy_rule,) if result.policy_rule else ())

        wait = 0.0
        if result.state is State.COMPLETED:
            content = result.value.content
            errors = validate(content)
            _record_check(dispatcher, request_id, result.call_id, attempt, errors)
            if not errors:
                return ModelOutcome(
                    content=content, attempts=len(call_ids), call_ids=tuple(call_ids)
                )
            last_failure, last_error = "schema_invalid", "schema_invalid"
            invalid_text = json.dumps(content, ensure_ascii=False, sort_keys=True)
        else:
            error = result.value if isinstance(result.value, ModelError) else None
            error_class = result.error_class or "provider_5xx"
            last_error = error_class
            if error_class in FATAL_CLASSES:
                return fail("model_unavailable", error=error_class, fatal=True)
            if error_class == "bad_request":
                return fail("model_unavailable", error=error_class)
            if error_class == "schema_invalid":
                errors = [NOT_JSON]
                _record_check(dispatcher, request_id, result.call_id, attempt, errors)
                last_failure = "schema_invalid"
                invalid_text = (error.raw_text if error is not None else None) or ""
            elif error_class in ONE_MORE_TRY:
                last_failure = "model_unavailable"
                if one_more_used:
                    return fail("model_unavailable", error=error_class)
                one_more_used = True
                if error_class == "truncated":
                    current = replace(
                        current, max_tokens=min(current.max_tokens * 2, policy.max_tokens_cap)
                    )
            elif error_class == "rate_limit":
                last_failure = "model_unavailable"
                named = error.retry_after_s if error is not None else None
                wait = policy.rate_limit_default_s if named is None else named
                if wait > policy.rate_limit_cap_s:
                    return fail("model_unavailable", error=error_class)
            else:  # TRANSIENT, and any class this table does not name
                last_failure = "model_unavailable"
                wait = min(
                    policy.backoff_base_s * 2 ** (attempt - 1) + jitter() * policy.jitter_s,
                    policy.backoff_cap_s,
                )

        if last_failure == "schema_invalid":
            if repairs_used >= policy.repairs:
                return fail("schema_invalid", error="schema_invalid")
            repairs_used += 1
            current = (
                repair(request, errors, invalid_text, repairs_used)
                if repair is not None
                else request
            )

        previous = result
        if attempt < policy.max_attempts:
            backoff_ms = round(wait * 1000) if wait > 0 else None
            if wait > 0:
                await sleep(wait)

    return fail(last_failure or "model_unavailable", error=last_error)


def _schema_validator(request: ModelRequest) -> Validator:
    schema = request.schema
    if schema is None:
        return lambda content: []
    return lambda content: check(content, schema)


def _record_check(
    dispatcher: Dispatcher, request_id: str, call_id: str, attempt: int, errors: list[str]
) -> None:
    dispatcher.record_control(
        "schema_check",
        request_id=request_id,
        call_id=call_id,
        attempt=attempt,
        ok=not errors,
        errors=errors or None,
    )
