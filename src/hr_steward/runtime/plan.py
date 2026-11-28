"""The plan of one request (decision 29): built by code, recorded, then run step by step.

The model only routes and extracts. It never chooses a tool. After routing, the feature
handler's code builds the plan, an ordered list of tool steps with arguments taken from the
validated extraction. The dispatcher writes it as one `plan` control record per request,
then runs the steps through the one dispatch path, so every step is checked by the hooks
as it leaves the queue.

`budgets.actions_per_decision` (BUDGET-07) is the queue limit: how many plan steps may be
in the queue at once. Up to that many steps are proposed and queued ahead. Each waits for
the step before it to finish and pass its check, then for its turn, and the policy is
checked again as it leaves the queue. A step that does not complete ends the plan: the
steps still queued are withdrawn, `cancelled` and never dispatched. A stop cancels them
where they wait.
"""

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from hr_steward.runtime.dispatcher import CallResult, Dispatcher, Proposal, Ticket
from hr_steward.runtime.redact import redact, safe_name
from hr_steward.runtime.tools import Effect

QUEUE_MODE = "queued"
WITHDRAWN = "cancelled: an earlier step did not complete, never dispatched"
# A read that failed for one of these reasons may be tried again, up to its step's limit.
RETRYABLE = frozenset({"timeout", "network", "provider_5xx"})
RETRY_BACKOFF_MS = 200

# Called after each completed step with its number and result. A returned reason code ends
# the plan by rule: the later steps never run, and `plan_end` names the reason.
StepCheck = Callable[[int, "CallResult"], "str | None | Awaitable[str | None]"]
# Called after each step finishes, completed or not, with its number and final result.
Progress = Callable[[int, "CallResult"], None]
Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class PlanStep:
    tool: str
    args: dict[str, Any]
    reason: str
    verifies: int | None = None  # the step number of the write this step reads back
    attempts: int = 1  # how often a read may be tried (budgets.tool_read_attempts)
    # A read that still fails after its attempts is skipped and the plan goes on. A write
    # is never skipped, whatever this says. The monthly report marks its attendance reads.
    optional: bool = False


@dataclass(frozen=True)
class Plan:
    request_id: str
    route: str
    feature: str
    steps: tuple[PlanStep, ...]

    def __post_init__(self) -> None:
        if not self.steps:
            raise ValueError("a plan needs at least one step")
        for number, step in enumerate(self.steps, start=1):
            if step.verifies is not None and not 1 <= step.verifies < number:
                raise ValueError(f"step {number} can only verify an earlier step")
            if step.attempts < 1:
                raise ValueError(f"step {number} needs at least one attempt")


@dataclass(frozen=True)
class PlanResult:
    results: tuple[CallResult, ...]
    stopped_at: int | None = None
    data: dict[int, Any] = field(default_factory=dict)
    ended_after: int | None = None  # the step after which a check ended the plan
    end_reason: str | None = None
    last: dict[int, CallResult] = field(default_factory=dict)  # final attempt of each step
    skipped: tuple[int, ...] = ()  # optional reads that failed and were skipped

    @property
    def completed(self) -> bool:
        return self.stopped_at is None and self.ended_after is None


async def run_plan(
    dispatcher: Dispatcher,
    plan: Plan,
    *,
    queue_limit: int,
    check: StepCheck | None = None,
    sleep: Sleep = asyncio.sleep,
    progress: Progress | None = None,
) -> PlanResult:
    if queue_limit < 1:
        raise ValueError("the queue limit must be at least 1")
    if not dispatcher.claim_plan(plan.request_id):
        raise ValueError(f"{plan.request_id} already has a plan")
    dispatcher.record_control(
        "plan",
        request_id=plan.request_id,
        route=plan.route,
        feature=plan.feature,
        decided_by="code",
        queue_limit=queue_limit,
        queue_mode=QUEUE_MODE,
        steps=[
            {
                "n": n,
                "tool": safe_name(step.tool),
                "args_redacted": redact(step.args),
                "verifies": step.verifies,
                "attempts": step.attempts if step.attempts > 1 else None,
            }
            for n, step in enumerate(plan.steps, start=1)
        ],
        rule_ids=["BUDGET-07"],
    )
    results: list[CallResult] = []
    last: dict[int, CallResult] = {}
    call_ids: dict[int, str] = {}
    data: dict[int, Any] = {}
    stopped_at: int | None = None
    ended_after: int | None = None
    end_reason: str | None = None
    skipped: list[int] = []
    gates: dict[int, asyncio.Event] = {}
    tickets: dict[int, Ticket] = {}
    tasks: dict[int, asyncio.Task[CallResult]] = {}
    total = len(plan.steps)
    proposed = 0  # the highest step number proposed so far
    blocked = False  # a step was denied when proposed, so no later step is proposed
    opened = 1  # the highest step whose gate is open: the steps before it are done

    def proposal(number: int, **fields: Any) -> Proposal:
        step = plan.steps[number - 1]
        return Proposal.tool(
            step.tool,
            step.args,
            reason=step.reason,
            request_id=plan.request_id,
            step=number,
            feature=plan.feature,
            route=plan.route,
            verifies=call_ids.get(step.verifies) if step.verifies is not None else None,
            **fields,
        )

    def fill(current: int) -> None:
        """Propose and queue steps until `queue_limit` steps are in the window."""
        nonlocal proposed, blocked
        while not blocked and proposed < total and proposed - current + 1 < queue_limit:
            number = proposed + 1
            ticket = dispatcher.propose(proposal(number))
            proposed = number
            tickets[number] = ticket
            call_ids[number] = ticket.call_id
            if ticket.ended is not None:
                blocked = True
                continue
            gate = gates[number] = asyncio.Event()
            if number <= opened:
                gate.set()
            tasks[number] = asyncio.ensure_future(dispatcher.run_ticket(ticket, gate=gate))

    try:
        for number, step in enumerate(plan.steps, start=1):
            fill(number)
            first = tickets[number]
            result = first.ended if first.ended is not None else await tasks[number]
            results.append(result)
            # Only a read is ever tried again. A write runs once, whatever the step says.
            attempts = step.attempts if dispatcher.effect_of(step.tool) is Effect.READ else 1
            for attempt in range(2, attempts + 1):
                if result.ok or result.error_class not in RETRYABLE or result.stop:
                    break
                backoff = RETRY_BACKOFF_MS * (attempt - 1)
                await sleep(backoff / 1000)
                result = await dispatcher.dispatch(
                    proposal(
                        number,
                        retry_of=result.call_id,
                        attempt=attempt,
                        backoff_ms=backoff,
                    )
                )
                results.append(result)
            last[number] = result
            call_ids[number] = result.call_id
            if progress is not None:
                progress(number, result)
            if not result.ok:
                read = dispatcher.effect_of(step.tool) is Effect.READ
                if step.optional and read and not result.stop and result.error_class:
                    # A read that failed for good: skipped, and the plan goes on.
                    skipped.append(number)
                    opened = number + 1
                    if opened in gates:
                        gates[opened].set()
                    continue
                stopped_at = number
                break
            data[number] = result.value
            if check is not None:
                reason = check(number, result)
                if inspect.isawaitable(reason):
                    reason = await reason
                if reason is not None:
                    # Recorded even after the last step, so a plan never counts as completed
                    # when a rule said no.
                    ended_after, end_reason = number, reason
                    break
            opened = number + 1
            if opened in gates:
                gates[opened].set()
    finally:
        waiting = [tickets[n].call_id for n in sorted(tasks) if not tasks[n].done()]
        withdrawn = dispatcher.withdraw(waiting, WITHDRAWN)
        pending = [task for task in tasks.values() if not task.done()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
    done = len(last) - (1 if stopped_at is not None else 0) - len(skipped)
    dispatcher.record_control(
        "plan_end",
        request_id=plan.request_id,
        steps_total=len(plan.steps),
        steps_done=done,
        stopped_at=stopped_at,
        state=last[stopped_at].state.value if stopped_at is not None else None,
        ended_by="rule" if ended_after is not None else None,
        end_reason=end_reason,
        withdrawn=withdrawn or None,
        skipped=skipped or None,
    )
    return PlanResult(
        results=tuple(results),
        stopped_at=stopped_at,
        data=data,
        ended_after=ended_after,
        end_reason=end_reason,
        last=last,
        skipped=tuple(skipped),
    )
