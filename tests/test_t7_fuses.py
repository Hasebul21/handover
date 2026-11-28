"""T-7, budget caps, and the fuses that stop a request or pause a run.

- BUDGET-09, no progress: the third identical call in a row in one request is denied, and
  the dispatcher writes a hand-over note for HR. Retries are bounded by BUDGET-05, so they
  do not count as repeats.
- BUDGET-10, per-request cost cap: checked before each model call. The test spends it on
  purpose and shows a clean stop: the next model call is denied with the cap named, and
  nothing runs after it.
- BUDGET-03 and BUDGET-11: three denials in a row, or six in one run, pause the run. A
  `run_paused` record names the rule, and no new request starts.
"""

import asyncio
from pathlib import Path

from hr_steward.policy.rules import load_rules
from hr_steward.runtime.stub_model import Reply
from hr_steward.runtime.tools import Effect, ToolRegistry

from support.builders import REQUEST_ID, model_call
from support.builders import tool_call as base_tool_call
from support.fakes import FakeTool
from support.traces import controls, record_in_state, records

CONTROL_TEST = "T-7"
RULES = load_rules(Path(__file__).resolve().parents[1] / "rules" / "rules.yaml")


def tool_call(name, args=None, **fields):
    fields.setdefault("route", "leave_request")
    return base_tool_call(name, args, **fields)


def start(runtime, tools=None, script=None):
    from hr_steward.runtime.stub_model import ScriptedModel

    registry = ToolRegistry()
    for name, (effect, adapter) in (tools or {}).items():
        registry.register(name, effect, adapter)
    return runtime.start_run(model=ScriptedModel(script or []), tools=registry, rules=RULES)


def test_the_third_identical_call_in_a_row_is_denied_with_a_hand_over_note(runtime):
    read = FakeTool()
    run = start(runtime, {"get_leave_balance": (Effect.READ, read)})

    async def go():
        return [await run.dispatch(tool_call("get_leave_balance")) for _ in range(3)]

    results = asyncio.run(go())
    run.finish()
    assert [r.state.value for r in results] == ["completed", "completed", "denied"]
    assert results[2].policy_rule == "BUDGET-09"
    assert len(read.calls) == 2
    recs = records(run.trace_path)
    assert record_in_state(recs, results[2].call_id, "proposed")["repeat"] == 3
    notes = controls(recs, "hand_over")
    assert len(notes) == 1 and notes[0]["request_id"] == REQUEST_ID
    assert notes[0]["rule_ids"] == ["BUDGET-09"]


def test_a_different_call_between_repeats_resets_the_count(runtime):
    run = start(
        runtime,
        {
            "get_leave_balance": (Effect.READ, FakeTool()),
            "get_leave_records": (Effect.READ, FakeTool()),
        },
    )

    async def go():
        names = [
            "get_leave_balance",
            "get_leave_balance",
            "get_leave_records",
            "get_leave_balance",
            "get_leave_balance",
        ]
        return [await run.dispatch(tool_call(n)) for n in names]

    assert all(r.ok for r in asyncio.run(go()))
    run.finish()


def test_retries_are_not_repeats(runtime):
    run = start(runtime, {"get_leave_balance": (Effect.READ, FakeTool())})

    async def go():
        first = await run.dispatch(tool_call("get_leave_balance"))
        second = await run.dispatch(
            tool_call("get_leave_balance", retry_of=first.call_id, attempt=2)
        )
        third = await run.dispatch(
            tool_call("get_leave_balance", retry_of=first.call_id, attempt=3)
        )
        return first, second, third

    assert all(r.ok for r in asyncio.run(go()))
    run.finish()


def test_spending_the_request_cap_on_purpose_stops_the_next_model_call(runtime):
    cap = RULES.data.budgets.cost_cap_usd_per_request
    spend = cap * 0.6
    script = [Reply({"type": "a"}, cost_usd=spend), Reply({"type": "b"}, cost_usd=spend)]
    run = start(runtime, script=script)

    async def go():
        first = await run.dispatch(model_call("one"))
        second = await run.dispatch(model_call("two"))
        return first, second

    first, second = asyncio.run(go())
    summary = run.finish()
    assert first.ok
    assert second.state.value == "denied" and second.policy_rule == "BUDGET-10"
    assert run.dispatcher.model.calls == 1, "the second model call never ran"
    recs = records(run.trace_path)
    denied = record_in_state(recs, second.call_id, "denied")
    assert f"{cap:g} USD" in denied["result_summary"]
    assert summary["outcome"] == "completed", "a request cap stops the request, not the run"


def test_another_request_has_its_own_cost_cap(runtime):
    cap = RULES.data.budgets.cost_cap_usd_per_request
    script = [Reply({"t": "a"}, cost_usd=cap * 0.6), Reply({"t": "b"}, cost_usd=cap * 0.6)]
    run = start(runtime, script=script)

    async def go():
        first = await run.dispatch(model_call("one"))
        second = await run.dispatch(model_call("two", request_id="req-20261201-0002"))
        return first, second

    first, second = asyncio.run(go())
    run.finish()
    assert first.ok and second.ok


def denied_calls(run, count, *, request_id=REQUEST_ID):
    async def go():
        return [
            await run.dispatch(tool_call("no_such_tool", request_id=request_id, step=i))
            for i in range(count)
        ]

    return asyncio.run(go())


def test_three_denials_in_a_row_pause_the_run(runtime):
    run = start(runtime)
    results = denied_calls(run, 3)
    assert all(r.state.value == "denied" for r in results)
    assert not run.accepting_requests
    assert run.start_request("req-20261201-0009") is False
    run.finish()
    recs = records(run.trace_path)
    paused = controls(recs, "run_paused")
    assert len(paused) == 1
    assert paused[0]["rule_ids"] == ["BUDGET-03"]
    assert paused[0]["consecutive_denials"] == 3
    refused = [r for r in controls(recs, "request_end") if r["request_id"] == "req-20261201-0009"]
    assert refused[0]["cause"] == "paused" and refused[0]["rule_ids"] == ["BUDGET-03"]


def test_six_denials_in_one_run_pause_it_even_when_spread_out(runtime):
    run = start(runtime, {"get_leave_balance": (Effect.READ, FakeTool())})

    async def go():
        for i in range(6):
            await run.dispatch(tool_call("no_such_tool", step=i))
            await run.dispatch(
                tool_call("get_leave_balance", args={"employee_id": f"E{i:03d}"}, step=i)
            )

    asyncio.run(go())
    assert not run.accepting_requests
    run.finish()
    paused = controls(records(run.trace_path), "run_paused")
    assert len(paused) == 1
    assert paused[0]["rule_ids"] == ["BUDGET-11"]
    assert paused[0]["total_denials"] == 6


def test_stop_denials_do_not_count_toward_a_pause(runtime):
    run = start(runtime, {"get_leave_balance": (Effect.READ, FakeTool())})
    run.request_stop("command")

    async def go():
        return [await run.dispatch(tool_call("get_leave_balance", step=i)) for i in range(4)]

    results = asyncio.run(go())
    assert all(r.policy_rule == "STOP-01" for r in results)
    assert run.dispatcher.paused is None
    run.finish()
