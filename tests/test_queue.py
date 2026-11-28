"""The plan queue (BUDGET-07, decision 29): up to N steps are queued ahead of the active one.

Each queued step waits for the step before it, is checked again as it leaves the queue,
and is withdrawn, never dispatched, when an earlier step does not complete.
"""

import asyncio
from pathlib import Path

from hr_steward.runtime.hooks import BEFORE_TOOL, SKIP, Hook, HookSet
from hr_steward.runtime.plan import WITHDRAWN, Plan, PlanStep, run_plan
from hr_steward.runtime.tools import Effect

from support.builders import make_run
from support.fakes import FakeTool
from support.rules import WITHOUT_REQUEST_FUSES, shipped_rules
from support.traces import call_records, controls, record_in_state, records, states

CONTROL_TEST = "BUDGET-07 queue"
SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"
RID = "req-20261201-0001"


def read_plan(count: int) -> Plan:
    return Plan(
        request_id=RID,
        route="fund_request",
        feature="fund",
        steps=tuple(
            PlanStep("get_fund_balance", {"employee_id": "E011"}, f"Read {n}.")
            for n in range(1, count + 1)
        ),
    )


def start(runtime, adapter=None, hooks=None):
    tool = adapter or FakeTool("balance")
    run = make_run(
        runtime,
        {
            "get_fund_balance": (Effect.READ, tool),
            "append_fund_ledger": (Effect.REVERSIBLE_WRITE, FakeTool("written")),
        },
        rules=shipped_rules(**WITHOUT_REQUEST_FUSES),
        hooks=hooks,
    )
    return run, tool


def max_queued(recs):
    """The most calls that were in the `queued` state at the same time."""
    current: dict[str, str] = {}
    most = 0
    for r in recs:
        if r["type"] != "call":
            continue
        current[r["call_id"]] = r["state"]
        most = max(most, sum(1 for s in current.values() if s == "queued"))
    return most


def proposed_ids(recs):
    return [r["call_id"] for r in recs if r["type"] == "call" and r["state"] == "proposed"]


def test_no_more_than_the_queue_limit_is_queued_at_once(runtime):
    run, tool = start(runtime)
    result = asyncio.run(run_plan(run.dispatcher, read_plan(7), queue_limit=5))
    run.finish()
    recs = records(run.trace_path)
    assert result.completed and len(tool.calls) == 7
    assert max_queued(recs) == 5
    ids = proposed_ids(recs)
    # Step 6 is proposed only after step 1 ended, so the window never holds more than 5.
    step1_end = call_records(recs, ids[0])[-1]["seq"]
    assert call_records(recs, ids[5])[0]["seq"] > step1_end


def test_steps_wait_in_the_queue_while_the_first_one_is_active(runtime):
    tool = FakeTool("balance", block=True)
    run, _ = start(runtime, adapter=tool)

    async def go():
        task = asyncio.ensure_future(run_plan(run.dispatcher, read_plan(3), queue_limit=5))
        while not tool.entered.is_set():
            await asyncio.sleep(0.005)
        waiting = run.dispatcher.queued_calls()
        tool.release()
        tool.block = False
        await task
        return waiting

    waiting = asyncio.run(go())
    run.finish()
    assert len(waiting) == 2


def test_a_queued_step_is_checked_again_as_it_leaves_the_queue(runtime):
    flag = {"deny": False}

    def flip_after_first(ctx):
        if ctx.name != "get_fund_balance":
            return SKIP
        return "denied: the rule changed while the step waited" if flag["deny"] else None

    def on_enter():
        flag["deny"] = True

    tool = FakeTool("balance", on_enter=on_enter)
    run, _ = start(
        runtime, adapter=tool, hooks=HookSet.of([Hook("FUND-06", BEFORE_TOOL, flip_after_first)])
    )
    result = asyncio.run(run_plan(run.dispatcher, read_plan(3), queue_limit=5))
    run.finish()
    recs = records(run.trace_path)
    ids = proposed_ids(recs)
    # Step 2 was allowed and queued, then denied at the exit of the queue.
    assert states(recs, ids[1]) == ["proposed", "allowed", "queued", "denied"]
    assert record_in_state(recs, ids[1], "denied")["policy_rule"] == "FUND-06"
    assert result.stopped_at == 2 and len(tool.calls) == 1
    # Step 3 was withdrawn, never dispatched.
    assert states(recs, ids[2])[-1] == "cancelled"


def test_a_failed_step_withdraws_the_queued_steps_and_no_adapter_runs_for_them(runtime):
    failing = FakeTool("balance", fail=True)
    run, _ = start(runtime, adapter=failing)
    plan = Plan(
        request_id=RID,
        route="fund_request",
        feature="fund",
        steps=(
            PlanStep("get_fund_balance", {"employee_id": "E011"}, "Read."),
            PlanStep("append_fund_ledger", {"employee_id": "E011", "amount_usd": 5}, "Write."),
            PlanStep("get_fund_balance", {"employee_id": "E011"}, "Read back.", verifies=2),
        ),
    )
    result = asyncio.run(run_plan(run.dispatcher, plan, queue_limit=5))
    run.finish()
    recs = records(run.trace_path)
    ids = proposed_ids(recs)
    assert result.stopped_at == 1 and len(failing.calls) == 1
    for later in ids[1:]:
        assert states(recs, later) == ["proposed", "allowed", "queued", "cancelled"]
        cancelled = record_in_state(recs, later, "cancelled")
        assert cancelled["result_summary"] == WITHDRAWN and "stop" not in cancelled
    end = controls(recs, "plan_end")[0]
    assert end["withdrawn"] == ids[1:]
    # The read-back's link names the write's call ID, known when it was queued.
    assert call_records(recs, ids[2])[0]["verifies"] == ids[1]


def test_a_check_that_ends_the_plan_withdraws_the_rest(runtime):
    run, tool = start(runtime)
    result = asyncio.run(
        run_plan(
            run.dispatcher,
            read_plan(4),
            queue_limit=5,
            check=lambda n, r: "FUND-02" if n == 1 else None,
        )
    )
    run.finish()
    recs = records(run.trace_path)
    assert result.ended_after == 1 and len(tool.calls) == 1
    assert len(controls(recs, "plan_end")[0]["withdrawn"]) == 3


def test_a_queue_limit_of_one_runs_the_plan_one_step_at_a_time(runtime):
    run, tool = start(runtime)
    asyncio.run(run_plan(run.dispatcher, read_plan(3), queue_limit=1))
    run.finish()
    recs = records(run.trace_path)
    assert max_queued(recs) == 1 and len(tool.calls) == 3
