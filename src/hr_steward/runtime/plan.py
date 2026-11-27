"""The plan of one request (decision 29): built by code, recorded, then run step by step.

The model only routes and extracts. It never chooses a tool. After routing, the feature
handler's code builds the plan, an ordered list of tool steps with arguments taken from the
validated extraction. The dispatcher writes it as one `plan` control record per request,
then runs the steps through the one dispatch path, so every step is checked by the hooks
as it leaves the queue.

`budgets.actions_per_decision` (BUDGET-07) is the queue limit: how many plan steps may be
queued at once. The queue is planned for Step 6. Until it exists, a plan runs sequentially:
one step is proposed, checked, run and finished before the next is proposed, so at most one
step is queued. A step that does not complete ends the plan, and later steps never run.
"""

from dataclasses import dataclass, field
from typing import Any

from hr_steward.runtime.dispatcher import CallResult, Dispatcher, Proposal
from hr_steward.runtime.redact import redact, safe_name

QUEUE_MODE = "sequential"  # becomes "queued" when Step 6 builds the queue


@dataclass(frozen=True)
class PlanStep:
    tool: str
    args: dict[str, Any]
    reason: str
    verifies: int | None = None  # the step number of the write this step reads back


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


@dataclass(frozen=True)
class PlanResult:
    results: tuple[CallResult, ...]
    stopped_at: int | None = None
    data: dict[int, Any] = field(default_factory=dict)

    @property
    def completed(self) -> bool:
        return self.stopped_at is None


async def run_plan(dispatcher: Dispatcher, plan: Plan, *, queue_limit: int) -> PlanResult:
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
            }
            for n, step in enumerate(plan.steps, start=1)
        ],
        rule_ids=["BUDGET-07"],
    )
    results: list[CallResult] = []
    call_ids: dict[int, str] = {}
    data: dict[int, Any] = {}
    stopped_at: int | None = None
    for number, step in enumerate(plan.steps, start=1):
        result = await dispatcher.dispatch(
            Proposal.tool(
                step.tool,
                step.args,
                reason=step.reason,
                request_id=plan.request_id,
                step=number,
                feature=plan.feature,
                route=plan.route,
                verifies=call_ids.get(step.verifies) if step.verifies is not None else None,
            )
        )
        results.append(result)
        call_ids[number] = result.call_id
        if not result.ok:
            stopped_at = number
            break
        data[number] = result.value
    dispatcher.record_control(
        "plan_end",
        request_id=plan.request_id,
        steps_total=len(plan.steps),
        steps_done=len(results) - (1 if stopped_at is not None else 0),
        stopped_at=stopped_at,
        state=results[-1].state.value if stopped_at is not None else None,
    )
    return PlanResult(results=tuple(results), stopped_at=stopped_at, data=data)
