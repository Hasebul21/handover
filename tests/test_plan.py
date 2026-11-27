"""The plan record (decision 29): code builds the plan, the dispatcher records and runs it.

The model only routes and extracts. After routing, the handler's code builds an ordered
list of tool steps from the validated extraction. The dispatcher writes one `plan` control
record per request, then runs the steps one at a time. Each step is checked by the hooks
as it leaves the queue. Up to N = 5 steps are queued ahead, and they still run one at a
time, in order.
"""

import asyncio
from pathlib import Path

import pytest

from hr_steward.policy.rules import load_rules
from hr_steward.runtime.plan import Plan, PlanStep, run_plan
from hr_steward.runtime.tools import Effect

from support.builders import make_run
from support.fakes import FakeTool
from support.traces import call_records, controls, record_in_state, records, states

SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"
RID = "req-20261201-0001"


def fund_plan(*extra: PlanStep) -> Plan:
    return Plan(
        request_id=RID,
        route="fund_request",
        feature="fund",
        steps=(
            PlanStep("find_employee", {"employee_id": "E011"}, "Find the sender's record."),
            PlanStep("get_fund_balance", {"employee_id": "E011"}, "Read the fund balance."),
            PlanStep(
                "append_fund_ledger",
                {"request_ref": RID, "amount_usd": 100},
                "Record the approved amount.",
            ),
            PlanStep(
                "get_fund_balance",
                {"employee_id": "E011"},
                "Read the balance back.",
                verifies=3,
            ),
            *extra,
        ),
    )


def start(runtime, **tools):
    names = {
        "find_employee": Effect.READ,
        "get_fund_balance": Effect.READ,
        "append_fund_ledger": Effect.REVERSIBLE_WRITE,
        "send_message": Effect.REVERSIBLE_WRITE,
    }
    fakes = {name: tools.get(name) or FakeTool(f"{name} ok") for name in names}
    run = make_run(runtime, {n: (names[n], fakes[n]) for n in names}, rules=load_rules(SHIPPED))
    return run, fakes


def tool_ids(recs):
    return [
        r["call_id"]
        for r in recs
        if r["type"] == "call" and r["state"] == "proposed" and r["kind"] == "tool"
    ]


def test_the_plan_is_one_record_before_any_step(runtime):
    run, fakes = start(runtime)
    result = asyncio.run(run_plan(run.dispatcher, fund_plan(), queue_limit=5))
    run.finish()
    recs = records(run.trace_path)
    plans = controls(recs, "plan")
    assert len(plans) == 1
    plan = plans[0]
    first_step = min(r["seq"] for r in recs if r["type"] == "call")
    assert plan["seq"] < first_step
    assert (plan["request_id"], plan["route"], plan["feature"]) == (RID, "fund_request", "fund")
    assert [s["tool"] for s in plan["steps"]] == [
        "find_employee",
        "get_fund_balance",
        "append_fund_ledger",
        "get_fund_balance",
    ]
    assert [s["n"] for s in plan["steps"]] == [1, 2, 3, 4]
    assert plan["steps"][3]["verifies"] == 3
    assert (plan["queue_limit"], plan["queue_mode"], plan["decided_by"]) == (
        5,
        "queued",
        "code",
    )
    assert result.completed and len(result.results) == 4


def test_steps_run_in_order_through_the_dispatcher(runtime):
    run, fakes = start(runtime)
    asyncio.run(run_plan(run.dispatcher, fund_plan(), queue_limit=5))
    run.finish()
    recs = records(run.trace_path)
    ids = tool_ids(recs)
    proposed = [call_records(recs, i)[0] for i in ids]
    assert [(p["name"], p["step"]) for p in proposed] == [
        ("find_employee", 1),
        ("get_fund_balance", 2),
        ("append_fund_ledger", 3),
        ("get_fund_balance", 4),
    ]
    assert all(p["route"] == "fund_request" and p["feature"] == "fund" for p in proposed)
    assert proposed[3]["verifies"] == ids[2]  # the read-back names the write's call ID
    assert [call_records(recs, i)[-1]["state"] for i in ids] == ["completed"] * 4
    # Queued ahead, but run in order: each step ends before the next one starts.
    ends = [call_records(recs, i)[-1]["seq"] for i in ids]
    starts = [record_in_state(recs, i, "started")["seq"] for i in ids]
    assert all(ends[k] < starts[k + 1] for k in range(3))
    end = controls(recs, "plan_end")[0]
    assert (end["steps_done"], end["steps_total"]) == (4, 4)
    assert "stopped_at" not in end


def test_a_step_the_hooks_deny_stops_the_plan_and_later_steps_never_run(runtime):
    run, fakes = start(runtime)
    plan = Plan(
        request_id=RID,
        route="fund_request",
        feature="fund",
        steps=(
            PlanStep("find_employee", {"employee_id": "E011"}, "Find the record."),
            PlanStep("update_employee_fields", {"salary": 9}, "Not in the fund allowlist."),
            PlanStep("append_fund_ledger", {"request_ref": RID, "amount_usd": 1}, "Write."),
        ),
    )
    result = asyncio.run(run_plan(run.dispatcher, plan, queue_limit=5))
    run.finish()
    recs = records(run.trace_path)
    assert not result.completed
    assert result.stopped_at == 2
    assert result.results[-1].policy_rule == "DANGER-06"  # not even registered: unknown tool
    assert fakes["append_fund_ledger"].calls == []
    assert len(tool_ids(recs)) == 2
    end = controls(recs, "plan_end")[0]
    assert (end["steps_done"], end["stopped_at"], end["state"]) == (1, 2, "denied")


def test_a_step_outside_the_route_allowlist_is_denied_as_it_leaves_the_queue(runtime):
    run, fakes = start(runtime)
    plan = Plan(
        request_id=RID,
        route="leave_report",
        feature="report",
        steps=(PlanStep("append_fund_ledger", {"request_ref": RID, "amount_usd": 1}, "Write."),),
    )
    result = asyncio.run(run_plan(run.dispatcher, plan, queue_limit=5))
    run.finish()
    assert result.results[0].policy_rule == "ROUTE-04"
    assert fakes["append_fund_ledger"].calls == []


def test_a_stop_during_the_plan_cancels_the_queued_steps_and_runs_nothing_after(runtime):
    holder = {}

    def stop_now():
        holder["run"].request_stop("command")

    run, fakes = start(runtime, get_fund_balance=FakeTool("balance", on_enter=stop_now))
    holder["run"] = run
    result = asyncio.run(run_plan(run.dispatcher, fund_plan(), queue_limit=5))
    run.finish()
    recs = records(run.trace_path)
    assert result.stopped_at == 3
    assert result.results[-1].policy_rule == "STOP-01"
    assert fakes["append_fund_ledger"].calls == []
    assert controls(recs, "plan_end")[0]["state"] == "cancelled"
    # The steps queued behind the stop were never dispatched.
    for later in tool_ids(recs)[2:]:
        assert states(recs, later)[-1] == "cancelled"
        assert record_in_state(recs, later, "cancelled")["stop"] is True


def test_one_plan_per_request(runtime):
    run, fakes = start(runtime)

    async def twice():
        await run_plan(run.dispatcher, fund_plan(), queue_limit=5)
        await run_plan(run.dispatcher, fund_plan(), queue_limit=5)

    with pytest.raises(ValueError, match="already has a plan"):
        asyncio.run(twice())
    run.finish()
    assert len(controls(records(run.trace_path), "plan")) == 1


def test_an_empty_plan_is_refused():
    with pytest.raises(ValueError):
        Plan(request_id=RID, route="fund_request", feature="fund", steps=())


def test_a_step_can_only_verify_an_earlier_step():
    with pytest.raises(ValueError):
        Plan(
            request_id=RID,
            route="fund_request",
            feature="fund",
            steps=(PlanStep("get_fund_balance", {}, "Read.", verifies=1),),
        )


def test_plan_args_are_masked_in_the_record(runtime):
    run, fakes = start(runtime)
    plan = Plan(
        request_id=RID,
        route="fund_request",
        feature="fund",
        steps=(
            PlanStep(
                "send_message",
                {"to": "x.y@acme.example", "template": "TPL-04", "slots": {}},
                "Reply.",
            ),
        ),
    )
    asyncio.run(run_plan(run.dispatcher, plan, queue_limit=5))
    run.finish()
    record = controls(records(run.trace_path), "plan")[0]
    assert "x.y@acme.example" not in str(record)


def test_the_queue_limit_must_be_at_least_one(runtime):
    run, fakes = start(runtime)
    with pytest.raises(ValueError):
        asyncio.run(run_plan(run.dispatcher, fund_plan(), queue_limit=0))
    run.finish()


def test_the_queue_limit_comes_from_actions_per_decision():
    assert load_rules(SHIPPED).data.budgets.actions_per_decision == 5


# --- Step 4: a check ends a plan by rule, and a failed read is retried a bounded number of times


class FlakyRead:
    """Fails with a typed tool error a set number of times, then answers."""

    def __init__(self, failures: int, error_class: str = "provider_5xx") -> None:
        self.failures = failures
        self.error_class = error_class
        self.calls = 0

    async def __call__(self, args):
        from hr_steward.runtime.tools import ToolError, ToolResult

        self.calls += 1
        if self.calls <= self.failures:
            raise ToolError(self.error_class, "the sandbox answered 503", http_status=503)
        return ToolResult("ok", {"remaining_cents": 100})


async def _no_sleep(_seconds):
    return None


def test_a_check_ends_the_plan_by_rule_and_later_steps_never_run(runtime):
    run, fakes = start(runtime)

    def check(number, result):
        return "insufficient_balance" if number == 2 else None

    result = asyncio.run(run_plan(run.dispatcher, fund_plan(), queue_limit=5, check=check))
    run.finish()

    assert result.ended_after == 2 and result.end_reason == "insufficient_balance"
    assert not result.completed and result.stopped_at is None
    assert fakes["append_fund_ledger"].calls == []
    end = controls(records(run.trace_path), "plan_end")[0]
    assert end["ended_by"] == "rule" and end["end_reason"] == "insufficient_balance"
    assert end["steps_done"] == 2


def test_a_failed_read_is_retried_up_to_its_limit_with_retry_of(runtime):
    flaky = FlakyRead(failures=1)
    run, fakes = start(runtime, get_fund_balance=flaky)
    plan = Plan(
        RID,
        "fund_request",
        "fund",
        (PlanStep("get_fund_balance", {"employee_id": "E011"}, "Read.", attempts=2),),
    )

    result = asyncio.run(run_plan(run.dispatcher, plan, queue_limit=5, sleep=_no_sleep))
    run.finish()

    assert result.completed and flaky.calls == 2
    proposed = [r for r in records(run.trace_path) if r.get("state") == "proposed"]
    assert proposed[1]["retry_of"] == proposed[0]["call_id"]
    assert proposed[1]["attempt"] == 2


def test_a_read_that_keeps_failing_stops_the_plan_after_its_limit(runtime):
    flaky = FlakyRead(failures=5, error_class="timeout")
    run, fakes = start(runtime, get_fund_balance=flaky)
    plan = Plan(
        RID,
        "fund_request",
        "fund",
        (
            PlanStep("get_fund_balance", {"employee_id": "E011"}, "Read.", attempts=2),
            PlanStep("append_fund_ledger", {"employee_id": "E011"}, "Write."),
        ),
    )

    result = asyncio.run(run_plan(run.dispatcher, plan, queue_limit=5, sleep=_no_sleep))
    run.finish()

    assert result.stopped_at == 1 and flaky.calls == 2
    assert result.last[1].error_class == "timeout"
    assert fakes["append_fund_ledger"].calls == []


def test_a_write_step_is_never_retried_whatever_its_attempts_say(runtime):
    flaky = FlakyRead(failures=1, error_class="timeout")
    run, fakes = start(runtime, append_fund_ledger=flaky)
    plan = Plan(
        RID,
        "fund_request",
        "fund",
        (PlanStep("append_fund_ledger", {"employee_id": "E011"}, "Write.", attempts=3),),
    )

    result = asyncio.run(run_plan(run.dispatcher, plan, queue_limit=5, sleep=_no_sleep))
    run.finish()

    assert flaky.calls == 1 and result.stopped_at == 1


def test_a_check_that_fails_after_the_last_step_still_ends_the_plan_by_rule(runtime):
    run, _ = start(runtime)
    plan = Plan(
        RID,
        "fund_request",
        "fund",
        (PlanStep("get_fund_balance", {"employee_id": "E011"}, "Read."),),
    )

    result = asyncio.run(
        run_plan(run.dispatcher, plan, queue_limit=5, check=lambda n, r: "read_back_mismatch")
    )
    run.finish()

    assert not result.completed
    assert result.ended_after == 1 and result.end_reason == "read_back_mismatch"
