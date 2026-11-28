"""The budget hooks: cost cap, steps, wall time and attempts per model call.

A budget stop is a denial that names the cap. The call never starts, so no model is
called and no tool runs after a limit is reached.
"""

import asyncio
from pathlib import Path

import yaml

from hr_steward.policy.rules import load_rules
from hr_steward.runtime.run import Runtime
from hr_steward.runtime.stub_model import Fail, Reply
from hr_steward.runtime.tools import CATALOGUE

from support.builders import make_run, model_call, tool_call
from support.fakes import FakeTool
from support.rules import WITHOUT_REQUEST_FUSES
from support.traces import record_in_state, records, states

SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def rules_with(tmp_path, **budgets):
    data = yaml.safe_load(SHIPPED.read_text())
    data["budgets"].update({**WITHOUT_REQUEST_FUSES, **budgets})
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    return load_rules(path)


def lookup():
    return {"find_employee": (CATALOGUE["find_employee"], FakeTool())}


def find(**fields):
    return tool_call("find_employee", {"employee_id": "E011"}, route="fund_request", **fields)


def run_all(run, *proposals):
    async def go():
        return [await run.dispatch(p) for p in proposals]

    results = asyncio.run(go())
    run.close()
    return results, records(run.trace_path)


def assert_stopped(result, recs, rule, hook):
    assert states(recs, result.call_id) == ["proposed", "denied"]
    denied = record_in_state(recs, result.call_id, "denied")
    assert denied["policy_rule"] == rule
    assert denied["rule_ids"] == [rule]
    assert denied["hook"] == hook
    assert denied["result_summary"].startswith("denied")


def started_model_calls(recs):
    proposed = {r["call_id"] for r in recs if r.get("state") == "proposed" and r["kind"] == "model"}
    return [r for r in recs if r.get("state") == "started" and r["call_id"] in proposed]


# --- BUDGET-01: the cost cap, checked before each model call ---


def test_a_call_that_would_pass_the_cap_is_denied_and_the_model_is_not_called(runtime, tmp_path):
    run = make_run(
        runtime,
        script=[Reply({}, cost_usd=1.5), Reply({}, cost_usd=0.6)],
        rules=rules_with(tmp_path),
    )

    (first, second), recs = run_all(run, model_call(), model_call())

    assert first.ok
    assert_stopped(second, recs, "BUDGET-01", "before_model")
    assert len(started_model_calls(recs)) == 1


def test_a_call_that_lands_exactly_on_the_cap_is_allowed(runtime, tmp_path):
    run = make_run(
        runtime,
        script=[Reply({}, cost_usd=1.5), Reply({}, cost_usd=0.5)],
        rules=rules_with(tmp_path),
    )

    (first, second), _ = run_all(run, model_call(), model_call())

    assert first.ok and second.ok


def test_one_call_over_a_tiny_cap_is_denied_before_any_model_call(runtime, tmp_path):
    rules = rules_with(tmp_path, cost_cap_usd_per_run=0.01)
    run = make_run(runtime, script=[Reply({}, cost_usd=0.02)], rules=rules)

    (result,), recs = run_all(run, model_call())

    assert_stopped(result, recs, "BUDGET-01", "before_model")
    assert started_model_calls(recs) == []


def test_the_cost_of_a_failed_call_counts_against_the_cap(runtime, tmp_path):
    run = make_run(
        runtime,
        script=[Fail("timeout", cost_usd=1.9), Reply({}, cost_usd=0.2)],
        rules=rules_with(tmp_path),
    )

    (first, second), recs = run_all(run, model_call(), model_call(attempt=2))

    assert not first.ok
    assert_stopped(second, recs, "BUDGET-01", "before_model")


def test_the_cost_cap_does_not_stop_a_tool_call(runtime, tmp_path):
    tools = lookup()
    run = make_run(
        runtime,
        tools,
        script=[Reply({}, cost_usd=2.0)],
        rules=rules_with(tmp_path),
    )

    (model, tool), _ = run_all(run, model_call(), find())

    assert model.ok and tool.ok


# --- BUDGET-02: the step limit ---


def test_the_call_after_the_step_limit_is_denied_for_a_tool(runtime, tmp_path):
    run = make_run(runtime, lookup(), rules=rules_with(tmp_path, max_steps_per_run=3))

    results, recs = run_all(run, find(), find(), find(), find())

    assert [r.ok for r in results] == [True, True, True, False]
    assert_stopped(results[3], recs, "BUDGET-02", "before_tool")


def test_the_call_after_the_step_limit_is_denied_for_a_model_call(runtime, tmp_path):
    run = make_run(
        runtime,
        lookup(),
        script=[Reply({})],
        rules=rules_with(tmp_path, max_steps_per_run=2),
    )

    results, recs = run_all(run, find(), model_call(), model_call())

    assert [r.ok for r in results] == [True, True, False]
    assert_stopped(results[2], recs, "BUDGET-02", "before_model")
    assert len(started_model_calls(recs)) == 1


def test_a_denied_call_still_counts_as_a_step(runtime, tmp_path):
    run = make_run(runtime, lookup(), rules=rules_with(tmp_path, max_steps_per_run=2))

    # The first call names no route and is denied. The second is allowed. The third is over.
    results, recs = run_all(run, tool_call("find_employee"), find(), find())

    assert [r.ok for r in results] == [False, True, False]
    assert_stopped(results[2], recs, "BUDGET-02", "before_tool")


# --- BUDGET-04: the wall-time limit ---


def test_a_call_after_the_wall_time_limit_is_denied_for_a_tool(traces_dir, tmp_path):
    clock = FakeClock()
    runtime = Runtime(traces_dir, clock_today="2026-12-01", clock=clock)
    run = make_run(runtime, lookup(), rules=rules_with(tmp_path, wall_time_seconds_per_run=10))

    async def go():
        first = await run.dispatch(find())
        clock.now += 10
        second = await run.dispatch(find())
        return first, second

    first, second = asyncio.run(go())
    run.close()

    assert first.ok
    assert_stopped(second, records(run.trace_path), "BUDGET-04", "before_tool")


def test_a_call_just_inside_the_wall_time_limit_is_allowed(traces_dir, tmp_path):
    clock = FakeClock()
    runtime = Runtime(traces_dir, clock_today="2026-12-01", clock=clock)
    run = make_run(runtime, lookup(), rules=rules_with(tmp_path, wall_time_seconds_per_run=10))

    async def go():
        clock.now += 9.9
        return await run.dispatch(find())

    assert asyncio.run(go()).ok
    run.close()


def test_a_model_call_after_the_wall_time_limit_is_denied(traces_dir, tmp_path):
    clock = FakeClock()
    runtime = Runtime(traces_dir, clock_today="2026-12-01", clock=clock)
    run = make_run(
        runtime,
        script=[Reply({})],
        rules=rules_with(tmp_path, wall_time_seconds_per_run=5),
    )

    async def go():
        clock.now += 6
        return await run.dispatch(model_call())

    result = asyncio.run(go())
    run.close()

    assert_stopped(result, records(run.trace_path), "BUDGET-04", "before_model")
    assert started_model_calls(records(run.trace_path)) == []


# --- BUDGET-05: attempts per model call ---


def test_an_attempt_past_the_limit_is_denied(runtime, tmp_path):
    run = make_run(runtime, script=[Reply({})], rules=rules_with(tmp_path))

    (third, fourth), recs = run_all(run, model_call(attempt=3), model_call(attempt=4))

    assert third.ok
    assert_stopped(fourth, recs, "BUDGET-05", "before_model")


# --- order and the trace ---


def test_a_budget_stop_wins_over_a_call_that_is_also_off_the_list(runtime, tmp_path):
    run = make_run(
        runtime,
        {"record_leave_approval": (CATALOGUE["record_leave_approval"], FakeTool())},
        rules=rules_with(tmp_path, max_steps_per_run=1),
    )
    off_list = tool_call("record_leave_approval", {"employee_id": "E011"}, route="fund_request")

    results, recs = run_all(run, tool_call("record_leave_approval"), off_list)

    assert_stopped(results[1], recs, "BUDGET-02", "before_tool")


def test_an_allowed_model_call_lists_the_budget_rules_that_held(runtime, tmp_path):
    run = make_run(runtime, script=[Reply({})], rules=rules_with(tmp_path))

    (result,), recs = run_all(run, model_call())

    allowed = record_in_state(recs, result.call_id, "allowed")
    assert set(allowed["rule_ids"]) == {
        "BUDGET-01",
        "BUDGET-02",
        "BUDGET-04",
        "BUDGET-05",
        "BUDGET-09",
        "BUDGET-10",
    }


def test_an_allowed_tool_call_lists_only_the_budget_rules_that_apply_to_tools(runtime, tmp_path):
    run = make_run(runtime, lookup(), rules=rules_with(tmp_path))

    (result,), recs = run_all(run, find())

    allowed = record_in_state(recs, result.call_id, "allowed")
    listed = set(allowed["rule_ids"])
    assert {"BUDGET-02", "BUDGET-04"} <= listed
    assert not {"BUDGET-01", "BUDGET-05"} & listed
