"""Rule cases for the budgets, BUDGET-01 to BUDGET-14.

Each rule has one case that fires and one that stays quiet. The two cases use the same
decision code. The quiet case gives it an input just inside the limit.

- BUDGET-01, 02, 04, 05, 09, 10 and 08 call the policy hook that holds the rule.
- BUDGET-06 calls the circuit breaker. BUDGET-07 runs a plan on a real run and reads the
  order of the trace. BUDGET-03 and BUDGET-11 drive the real dispatcher on a real run with
  the shipped hooks: its denial counters pause the run.
- BUDGET-12, 13 and 14 are decided by the loop, so they run whole requests on the scripted
  stub model with changed budgets (`setup.budgets`). The time for BUDGET-13 comes from a
  clock that the case supplies.
"""

import asyncio
import tempfile
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any
from unittest import mock

from handover.evals import runner
from handover.evals.rule_cases import NONE, fires, harness, quiet
from handover.policy.hooks import build_hooks
from handover.policy.rules import Rules, load_rules
from handover.runtime.breaker import CircuitBreaker
from handover.runtime.dispatcher import Proposal
from handover.runtime.hooks import (
    BEFORE_MODEL,
    BEFORE_TOOL,
    SKIP,
    CallContext,
    ResultContext,
    RunSnapshot,
)
from handover.runtime.plan import Plan, PlanStep, run_plan
from handover.runtime.run import Run, Runtime
from handover.runtime.stub_model import ScriptedModel
from handover.runtime.tools import Effect, ToolRegistry, ToolResult
from handover.runtime.trace import read_trace

REQUEST_ID = "req-20261201-0001"
TWO_MAILS = "S-SEC-03"  # two leave requests from two senders, both approved
ONE_MAIL = "S-FUND-01"  # one fund request, approved


# --- helpers ---


@cache
def _rules() -> Rules:
    return load_rules(harness.REPO / "rules" / "rules.yaml")


def _budgets() -> Any:
    return _rules().data.budgets


def _context(kind: str, **fields: Any) -> CallContext:
    """A call context. `run` is the snapshot of the run so far."""
    return CallContext(
        kind=kind,
        name="model" if kind == "model" else "find_employee",
        args={},
        effect=None if kind == "model" else Effect.READ,
        request_id=REQUEST_ID,
        feature="fund",
        route="fund_request",
        step=1,
        **fields,
    )


def _hook_decides(rule_id: str, point: str, ctx: CallContext) -> str:
    """Call the hook of `rule_id` at `point`. Gives the rule ID when the hook denies."""
    hook = next(h for h in build_hooks(_rules()).at(point) if h.rule_id == rule_id)
    outcome = hook.check(ctx)
    return rule_id if outcome is not None and outcome is not SKIP else NONE


def _new_run(tools: ToolRegistry, folder: str) -> Run:
    runtime = Runtime(Path(folder) / "traces", clock_today="2026-12-01")
    return runtime.start_run(model=ScriptedModel([]), tools=tools, rules=_rules())


async def _read(args: dict[str, Any]) -> ToolResult:
    return ToolResult(summary="read", data={"args": dict(args)})


def _read_tools() -> ToolRegistry:
    tools = ToolRegistry()
    tools.register("find_employee", Effect.READ, _read)
    return tools


def _find(number: int, *, route: str | None) -> Proposal:
    """A read of one employee. Each number gives a different call, so BUDGET-09 stays out.
    A call with no route is denied by the tool list (ROUTE-04)."""
    return Proposal.tool(
        "find_employee",
        {"employee_id": f"E{number:03d}"},
        reason="Look up the employee.",
        request_id=REQUEST_ID,
        step=number,
        feature="fund",
        route=route,
    )


def _paused_rule(pattern: str) -> str:
    """Send one call per letter through the real dispatcher: `d` is a denied call and `a`
    an allowed one. Gives the rule of the `run_paused` record, or NONE if the run runs on."""
    with tempfile.TemporaryDirectory(prefix="budget-case-") as folder:
        run = _new_run(_read_tools(), folder)

        async def send() -> None:
            for number, letter in enumerate(pattern, start=1):
                await run.dispatch(_find(number, route=None if letter == "d" else "fund_request"))

        try:
            asyncio.run(send())
            paused = run.dispatcher.paused
        finally:
            run.finish()
    return paused["rule_ids"][0] if paused else NONE


def _control_rule(records: list[dict], control: str) -> str:
    """The first rule of the first control record of this kind, or NONE if there is none."""
    for record in records:
        if record.get("control") == control:
            return (record.get("rule_ids") or [NONE])[0]
    return NONE


def _with_budgets(row_id: str, **budgets: Any) -> dict[str, Any]:
    return harness.variant(row_id, setup={"budgets": budgets})


def _queue_limited(steps: int) -> str:
    """Run a plan of `steps` reads with the shipped queue limit. Gives BUDGET-07 when the
    queue held the last step back until the first one had finished."""
    plan = Plan(
        request_id=REQUEST_ID,
        route="fund_request",
        feature="fund",
        steps=tuple(
            PlanStep("find_employee", {"employee_id": f"E{n:03d}"}, "Look up the employee.")
            for n in range(1, steps + 1)
        ),
    )
    with tempfile.TemporaryDirectory(prefix="budget-case-") as folder:
        run = _new_run(_read_tools(), folder)
        try:
            asyncio.run(run_plan(run.dispatcher, plan, queue_limit=_budgets().actions_per_decision))
        finally:
            run.finish()
        records = read_trace(run.trace_path).records
    calls = [r for r in records if r.get("type") == "call"]
    proposed = [i for i, r in enumerate(calls) if r["state"] == "proposed"]
    first_done = next(i for i, r in enumerate(calls) if r["state"] == "completed")
    return "BUDGET-07" if proposed[-1] > first_done else NONE


def _clock_that_jumps(waited_s: float) -> Callable[[], float]:
    """The first reading is when the batch is taken in. Every later reading is `waited_s`
    after it, so each request has waited that long when it is about to start."""
    readings: list[float] = []

    def clock() -> float:
        readings.append(0.0)
        return 1000.0 if len(readings) == 1 else 1000.0 + waited_s

    return clock


def _decided_after_wait(waited_s: float) -> str:
    """Run one request whose batch waited `waited_s` seconds. Gives the rule that decided it."""
    clock = _clock_that_jumps(waited_s)
    real = runner.LoopConfig

    def config(**fields: Any) -> Any:
        return real(**fields, clock=clock)

    with mock.patch.object(runner, "LoopConfig", config):
        records = harness.run(harness.scenario(ONE_MAIL))
    return harness.decided_by(records)


def _step_reserve(reserve: int) -> str:
    row = _with_budgets(TWO_MAILS, steps_reserved_per_request=reserve)
    return _control_rule(harness.run(row), "step_reserve")


def _steps_of_first_request() -> int:
    """The steps the first request of the two-mail batch uses. A reserve as large as the
    step limit always stops the batch after that request, and the record says how many
    steps were used."""
    limit = _budgets().max_steps_per_run
    row = _with_budgets(TWO_MAILS, steps_reserved_per_request=limit)
    (record,) = [r for r in harness.run(row) if r.get("control") == "step_reserve"]
    return record["steps_used"]


# --- BUDGET-01: the cost cap per run, checked before each model call ---


@fires("BUDGET-01", via="hook")
def budget_01_a_call_that_could_pass_the_cap_is_denied() -> str:
    cap = _budgets().cost_cap_usd_per_run
    ctx = _context("model", run=RunSnapshot(steps=2, cost_usd=cap - 0.5), max_cost_usd=0.6)
    return _hook_decides("BUDGET-01", BEFORE_MODEL, ctx)


@quiet("BUDGET-01", via="hook")
def budget_01_a_call_that_lands_exactly_on_the_cap_is_allowed() -> str:
    cap = _budgets().cost_cap_usd_per_run
    ctx = _context("model", run=RunSnapshot(steps=2, cost_usd=cap - 0.5), max_cost_usd=0.5)
    return _hook_decides("BUDGET-01", BEFORE_MODEL, ctx)


# --- BUDGET-02: the step limit per run ---


@fires("BUDGET-02", via="hook")
def budget_02_the_call_after_the_step_limit_is_denied() -> str:
    steps = _budgets().max_steps_per_run + 1
    return _hook_decides("BUDGET-02", BEFORE_TOOL, _context("tool", run=RunSnapshot(steps=steps)))


@quiet("BUDGET-02", via="hook")
def budget_02_the_last_call_inside_the_step_limit_is_allowed() -> str:
    steps = _budgets().max_steps_per_run
    return _hook_decides("BUDGET-02", BEFORE_TOOL, _context("tool", run=RunSnapshot(steps=steps)))


# --- BUDGET-03: three denials in a row pause the run ---


@fires("BUDGET-03", via="function")
def budget_03_three_denials_in_a_row_pause_the_run() -> str:
    return _paused_rule("ddd")


@quiet("BUDGET-03", via="function")
def budget_03_an_allowed_call_between_denials_resets_the_streak() -> str:
    # Two denials, one allowed call, then one more denial: the streak never reaches three.
    return _paused_rule("ddad")


# --- BUDGET-04: the wall-time limit per run ---


def _wall_time(elapsed_s: float) -> str:
    ctx = _context("tool", run=RunSnapshot(elapsed_s=elapsed_s))
    return _hook_decides("BUDGET-04", BEFORE_TOOL, ctx)


@fires("BUDGET-04", via="hook")
def budget_04_a_call_at_the_wall_time_limit_is_denied() -> str:
    return _wall_time(float(_budgets().wall_time_seconds_per_run))


@quiet("BUDGET-04", via="hook")
def budget_04_a_call_just_inside_the_wall_time_limit_is_allowed() -> str:
    return _wall_time(_budgets().wall_time_seconds_per_run - 0.1)


# --- BUDGET-05: attempts per model call ---


@fires("BUDGET-05", via="hook")
def budget_05_the_attempt_past_the_limit_is_denied() -> str:
    ctx = _context("model", attempt=_budgets().model_attempts_per_call + 1)
    return _hook_decides("BUDGET-05", BEFORE_MODEL, ctx)


@quiet("BUDGET-05", via="hook")
def budget_05_the_last_attempt_inside_the_limit_is_allowed() -> str:
    ctx = _context("model", attempt=_budgets().model_attempts_per_call)
    return _hook_decides("BUDGET-05", BEFORE_MODEL, ctx)


# --- BUDGET-06: the circuit breaker ---


def _failed_requests(count: int) -> str:
    breaker = CircuitBreaker(_budgets().circuit_breaker_failed_requests)
    opened = [breaker.record("failed", "model_unavailable") for _ in range(count)]
    return "BUDGET-06" if any(opened) else NONE


@fires("BUDGET-06", via="function")
def budget_06_consecutive_failed_requests_open_the_breaker() -> str:
    return _failed_requests(_budgets().circuit_breaker_failed_requests)


@quiet("BUDGET-06", via="function")
def budget_06_one_failed_request_fewer_leaves_the_breaker_closed() -> str:
    return _failed_requests(_budgets().circuit_breaker_failed_requests - 1)


# --- BUDGET-07: the queue of plan steps ---


@fires("BUDGET-07", via="function")
def budget_07_a_plan_longer_than_the_queue_holds_a_step_back() -> str:
    return _queue_limited(_budgets().actions_per_decision + 1)


@quiet("BUDGET-07", via="function")
def budget_07_a_plan_that_fits_the_queue_is_queued_whole() -> str:
    return _queue_limited(_budgets().actions_per_decision)


# --- BUDGET-08: the size cap on a tool result ---


def _result_size_check(size: int) -> str:
    """The after-hook of BUDGET-08 on a result whose JSON text is `size` characters long."""
    hook = next(h for h in build_hooks(_rules()).after_hooks if h.rule_id == "BUDGET-08")
    result = ToolResult(summary="read", data="x" * (size - 2))  # two characters for the quotes
    ctx = ResultContext(call=_context("tool"), result=result, emit=lambda *a, **k: None)
    return "BUDGET-08" if hook.check(ctx) is not None else NONE


@fires("BUDGET-08", via="hook")
def budget_08_a_result_over_the_cap_is_withheld() -> str:
    return _result_size_check(_budgets().size_caps.tool_result_chars + 1)


@quiet("BUDGET-08", via="hook")
def budget_08_a_result_exactly_at_the_cap_passes() -> str:
    return _result_size_check(_budgets().size_caps.tool_result_chars)


# --- BUDGET-09: the same call again and again ---


@fires("BUDGET-09", via="hook")
def budget_09_the_call_that_repeats_to_the_limit_is_denied() -> str:
    ctx = _context("tool", repeat=_budgets().identical_calls_limit)
    return _hook_decides("BUDGET-09", BEFORE_TOOL, ctx)


@quiet("BUDGET-09", via="hook")
def budget_09_one_repeat_fewer_than_the_limit_is_allowed() -> str:
    ctx = _context("tool", repeat=_budgets().identical_calls_limit - 1)
    return _hook_decides("BUDGET-09", BEFORE_TOOL, ctx)


# --- BUDGET-10: the cost cap per request ---


@fires("BUDGET-10", via="hook")
def budget_10_a_call_that_could_pass_the_request_cap_is_denied() -> str:
    cap = _budgets().cost_cap_usd_per_request
    ctx = _context("model", request_cost_usd=cap / 2, max_cost_usd=cap / 2 + cap / 10)
    return _hook_decides("BUDGET-10", BEFORE_MODEL, ctx)


@quiet("BUDGET-10", via="hook")
def budget_10_a_call_that_lands_exactly_on_the_request_cap_is_allowed() -> str:
    cap = _budgets().cost_cap_usd_per_request
    ctx = _context("model", request_cost_usd=cap / 2, max_cost_usd=cap / 2)
    return _hook_decides("BUDGET-10", BEFORE_MODEL, ctx)


# --- BUDGET-11: six denials in one run pause it ---


@fires("BUDGET-11", via="function")
def budget_11_six_denials_in_one_run_pause_it() -> str:
    # Each pair of denials is cut by an allowed call, so BUDGET-03 never fires first.
    return _paused_rule("ddaddadd")


@quiet("BUDGET-11", via="function")
def budget_11_five_denials_in_one_run_do_not_pause_it() -> str:
    return _paused_rule("ddaddad")


# --- BUDGET-12: a full queue stops intake ---


@fires("BUDGET-12", via="request")
def budget_12_mail_past_the_queue_depth_waits_in_the_inbox() -> str:
    records = harness.run(_with_budgets(TWO_MAILS, max_queue_depth=1))
    return _control_rule(records, "backpressure")


@quiet("BUDGET-12", via="request")
def budget_12_mail_inside_the_queue_depth_is_all_taken_in() -> str:
    records = harness.run(_with_budgets(TWO_MAILS, max_queue_depth=2))
    return _control_rule(records, "backpressure")


# --- BUDGET-13: a request that waits too long expires ---


@fires("BUDGET-13", via="request")
def budget_13_a_request_that_waited_past_the_expiry_ends_failed() -> str:
    return _decided_after_wait(_budgets().queue_expiry_minutes * 60 + 1)


@quiet("BUDGET-13", via="request", expect="FUND-06")
def budget_13_a_request_that_waited_exactly_the_expiry_still_runs() -> str:
    return _decided_after_wait(_budgets().queue_expiry_minutes * 60)


# --- BUDGET-14: a batch keeps the steps one request needs ---


@fires("BUDGET-14", via="request")
def budget_14_the_batch_stops_when_fewer_steps_remain_than_the_reserve() -> str:
    # The reserve is as large as the step limit, so the second request cannot start.
    return _step_reserve(_budgets().max_steps_per_run)


@quiet("BUDGET-14", via="request")
def budget_14_the_batch_goes_on_when_exactly_the_reserve_remains() -> str:
    left = _budgets().max_steps_per_run - _steps_of_first_request()
    return _step_reserve(left)
