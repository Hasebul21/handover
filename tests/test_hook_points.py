"""The three hook points in the dispatcher: before_model, before_tool and after_tool.

A before hook returns None when its rule holds, or a denial. An after hook sees a result
that has already come back, and can replace it. A write is never undone by an after hook:
the call ends `completed` and the hook decides only what the caller gets to see.
"""

import asyncio

import pytest

from hr_steward.runtime.hooks import (
    AFTER_TOOL,
    BEFORE_MODEL,
    BEFORE_TOOL,
    HOOK_POINTS,
    AfterHook,
    Denial,
    Hook,
    HookSet,
)
from hr_steward.runtime.run import Runtime
from hr_steward.runtime.stub_model import Fail, Reply, ScriptedModel
from hr_steward.runtime.tools import Effect, ToolResult

from support.builders import make_run, model_call, tool_call
from support.fakes import FakeTool
from support.traces import controls, record_in_state, records, states


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def distinct(values):
    """Policy runs twice for an allowed call (at proposal and at dequeue), so drop repeats."""
    return list(dict.fromkeys(values))


def dispatch_all(run, *proposals):
    async def go():
        return [await run.dispatch(p) for p in proposals]

    results = asyncio.run(go())
    run.close()
    return results


def test_there_are_three_hook_points():
    assert HOOK_POINTS == (BEFORE_MODEL, BEFORE_TOOL, AFTER_TOOL)
    assert (BEFORE_MODEL, BEFORE_TOOL, AFTER_TOOL) == ("before_model", "before_tool", "after_tool")


def test_a_before_hook_cannot_sit_at_the_after_point():
    with pytest.raises(ValueError, match="after_tool"):
        Hook("X-01", AFTER_TOOL, lambda ctx: None)


def test_an_after_hook_belongs_to_the_after_point():
    assert AfterHook("X-01", lambda ctx: None).point == AFTER_TOOL


# --- denials ---


def test_a_denial_can_name_more_rules_but_the_first_decides(runtime):
    hook = Hook(
        "DANGER-04", BEFORE_TOOL, lambda ctx: Denial("denied: protected field", also=("INFO-02",))
    )
    tool = FakeTool()
    run = make_run(
        runtime,
        {"update_employee_fields": (Effect.REVERSIBLE_WRITE, tool)},
        hooks=HookSet.of([hook]),
    )

    (result,) = dispatch_all(run, tool_call("update_employee_fields"))

    denied = record_in_state(records(run.trace_path), result.call_id, "denied")
    assert denied["policy_rule"] == "DANGER-04"
    assert denied["rule_ids"] == ["DANGER-04", "INFO-02"]
    assert denied["result_summary"] == "denied: protected field"
    assert tool.calls == []


# --- what a before hook can see ---


def test_a_hook_sees_the_step_count_including_the_current_call(runtime):
    seen = []
    hook = lambda ctx: seen.append((ctx.kind, ctx.run.steps)) or None  # noqa: E731
    deny_second = Hook("X-02", BEFORE_TOOL, lambda ctx: "denied: no" if ctx.step == 2 else None)
    run = make_run(
        runtime,
        {"get_leave_balance": (Effect.READ, FakeTool())},
        script=[Reply({"type": "other"})],
        hooks=HookSet.of(
            [Hook("X-01", BEFORE_MODEL, hook), Hook("X-01", BEFORE_TOOL, hook), deny_second]
        ),
    )

    dispatch_all(
        run,
        model_call(),
        tool_call("get_leave_balance", step=2),  # denied, but it still counts as a step
        tool_call("get_leave_balance", step=3),
    )

    assert distinct(steps for _, steps in seen) == [1, 2, 3]


def test_a_hook_sees_the_cost_so_far_from_completed_and_failed_model_calls(runtime):
    seen = []
    hook = Hook("BUDGET-01", BEFORE_MODEL, lambda ctx: seen.append(ctx.run.cost_usd) or None)
    run = make_run(
        runtime,
        script=[Reply({"type": "other"}, cost_usd=0.5), Fail("timeout", cost_usd=0.25), Reply({})],
        hooks=HookSet.of([hook]),
    )

    dispatch_all(run, model_call(), model_call(), model_call())

    assert distinct(seen) == [0.0, 0.5, 0.75]


def test_a_hook_sees_the_time_since_the_run_began(traces_dir):
    clock = FakeClock()
    seen = []
    hook = Hook("BUDGET-04", BEFORE_TOOL, lambda ctx: seen.append(ctx.run.elapsed_s) or None)
    run = make_run(
        Runtime(traces_dir, clock_today="2026-12-01", clock=clock),
        {"get_leave_balance": (Effect.READ, FakeTool())},
        hooks=HookSet.of([hook]),
    )

    async def go():
        await run.dispatch(tool_call("get_leave_balance"))
        clock.now += 30
        await run.dispatch(tool_call("get_leave_balance"))

    asyncio.run(go())
    run.close()

    assert distinct(seen) == [0, 30]


def test_a_hook_sees_the_most_the_next_model_call_can_cost(runtime):
    seen = []
    hook = Hook("BUDGET-01", BEFORE_MODEL, lambda ctx: seen.append(ctx.max_cost_usd) or None)
    run = make_run(
        runtime,
        script=[Reply({"type": "other"}, cost_usd=0.3)],
        hooks=HookSet.of([hook]),
    )

    dispatch_all(run, model_call())

    assert distinct(seen) == [0.3]


def test_a_tool_call_has_no_model_cost(runtime):
    seen = []
    hook = Hook("X-01", BEFORE_TOOL, lambda ctx: seen.append(ctx.max_cost_usd) or None)
    run = make_run(
        runtime, {"get_leave_balance": (Effect.READ, FakeTool())}, hooks=HookSet.of([hook])
    )

    dispatch_all(run, tool_call("get_leave_balance"))

    assert distinct(seen) == [0.0]


def test_a_hook_sees_the_attempt_number(runtime):
    seen = []
    hook = Hook("BUDGET-05", BEFORE_MODEL, lambda ctx: seen.append(ctx.attempt) or None)
    run = make_run(runtime, script=[Reply({}), Reply({})], hooks=HookSet.of([hook]))

    dispatch_all(run, model_call(), model_call(attempt=2))

    assert distinct(seen) == [1, 2]


def test_the_stub_reports_the_next_scripted_cost_as_the_most_a_call_can_cost():
    model = ScriptedModel([Reply({}, cost_usd=0.3), Fail("timeout", cost_usd=0.1)])
    request = model_call().request

    assert model.max_cost_usd(request) == 0.3
    asyncio.run(model.complete(request))
    assert model.max_cost_usd(request) == 0.1
    with pytest.raises(Exception, match="rate_limit|timeout"):
        asyncio.run(model.complete(request))
    assert model.max_cost_usd(request) == 0.0


# --- the after_tool point ---


def test_an_after_hook_can_replace_the_result_the_caller_gets(runtime):
    def shorten(ctx):
        return ToolResult(summary="trimmed", data={"kept": True})

    tool = FakeTool("a long result")
    run = make_run(
        runtime,
        {"get_leave_balance": (Effect.READ, tool)},
        hooks=HookSet.of([], after=[AfterHook("BUDGET-08", shorten)]),
    )

    (result,) = dispatch_all(run, tool_call("get_leave_balance"))

    assert result.value == {"kept": True}
    completed = record_in_state(records(run.trace_path), result.call_id, "completed")
    assert completed["result_summary"] == "trimmed"
    assert completed["hook"] == "after_tool"
    assert completed["rule_ids"] == ["BUDGET-08"]


def test_an_after_hook_that_changes_nothing_leaves_no_mark(runtime):
    tool = FakeTool("plain result")
    run = make_run(
        runtime,
        {"get_leave_balance": (Effect.READ, tool)},
        hooks=HookSet.of([], after=[AfterHook("BUDGET-08", lambda ctx: None)]),
    )

    (result,) = dispatch_all(run, tool_call("get_leave_balance"))

    completed = record_in_state(records(run.trace_path), result.call_id, "completed")
    assert result.value == {"args": {"employee_id": "E006"}}
    assert completed["result_summary"] == "plain result"
    assert "hook" not in completed
    assert "rule_ids" not in completed


def test_an_after_hook_sees_the_real_result_and_the_call(runtime):
    seen = {}

    def look(ctx):
        seen["name"] = ctx.call.name
        seen["args"] = ctx.call.args
        seen["request_id"] = ctx.call.request_id
        seen["effect"] = ctx.call.effect
        seen["data"] = ctx.result.data
        return None

    tool = FakeTool("found")
    run = make_run(
        runtime,
        {"get_leave_balance": (Effect.READ, tool)},
        hooks=HookSet.of([], after=[AfterHook("PRIV-01", look)]),
    )

    dispatch_all(run, tool_call("get_leave_balance", {"employee_id": "E011"}))

    assert seen == {
        "name": "get_leave_balance",
        "args": {"employee_id": "E011"},
        "request_id": "req-20261201-0001",
        "effect": Effect.READ,
        "data": {"args": {"employee_id": "E011"}},
    }


def test_each_after_hook_sees_the_result_the_one_before_left(runtime):
    def first(ctx):
        return ToolResult(summary="first", data=["one"])

    def second(ctx):
        return ToolResult(summary=ctx.result.summary + " second", data=[*ctx.result.data, "two"])

    run = make_run(
        runtime,
        {"get_leave_balance": (Effect.READ, FakeTool())},
        hooks=HookSet.of([], after=[AfterHook("A-01", first), AfterHook("A-02", second)]),
    )

    (result,) = dispatch_all(run, tool_call("get_leave_balance"))

    assert result.value == ["one", "two"]
    completed = record_in_state(records(run.trace_path), result.call_id, "completed")
    assert completed["result_summary"] == "first second"
    assert completed["rule_ids"] == ["A-01", "A-02"]


def test_a_failing_after_hook_withholds_the_result_but_the_write_stands(runtime):
    def broken(ctx):
        raise RuntimeError("boom with private text")

    tool = FakeTool("ledger entry written")
    run = make_run(
        runtime,
        {"append_fund_ledger": (Effect.REVERSIBLE_WRITE, tool)},
        hooks=HookSet.of([], after=[AfterHook("PRIV-01", broken)]),
    )

    (result,) = dispatch_all(run, tool_call("append_fund_ledger", feature="fund"))

    assert len(tool.calls) == 1
    assert result.ok is True
    assert result.value is None
    recs = records(run.trace_path)
    assert states(recs, result.call_id)[-1] == "completed"
    completed = record_in_state(recs, result.call_id, "completed")
    assert completed["hook"] == "after_tool"
    assert completed["rule_ids"] == ["PRIV-01"]
    assert "withheld" in completed["result_summary"]
    assert b"private text" not in run.trace_path.read_bytes()


def test_an_after_hook_does_not_run_for_a_denied_call(runtime):
    ran = []
    tool = FakeTool()
    run = make_run(
        runtime,
        {"get_leave_balance": (Effect.READ, tool)},
        hooks=HookSet.of(
            [Hook("ID-04", BEFORE_TOOL, lambda ctx: "denied: not allowed")],
            after=[AfterHook("PRIV-01", lambda ctx: ran.append(1) or None)],
        ),
    )

    dispatch_all(run, tool_call("get_leave_balance"))

    assert ran == []
    assert tool.calls == []


def test_an_after_hook_does_not_run_for_a_tool_that_failed(runtime):
    ran = []
    run = make_run(
        runtime,
        {"get_leave_balance": (Effect.READ, FakeTool(fail=True))},
        hooks=HookSet.of([], after=[AfterHook("PRIV-01", lambda ctx: ran.append(1) or None)]),
    )

    (result,) = dispatch_all(run, tool_call("get_leave_balance"))

    assert result.state.value == "failed"
    assert ran == []


def test_an_after_hook_can_write_a_control_record_before_the_call_ends(runtime):
    def tag(ctx):
        ctx.emit("injection_suspected", source=ctx.call.name, pattern="system:")
        return None

    run = make_run(
        runtime,
        {"read_attendance": (Effect.READ, FakeTool())},
        hooks=HookSet.of([], after=[AfterHook("DANGER-05", tag)]),
    )

    (result,) = dispatch_all(run, tool_call("read_attendance"))

    recs = records(run.trace_path)
    (note,) = controls(recs, "injection_suspected")
    assert note["request_id"] == "req-20261201-0001"
    assert (note["source"], note["pattern"]) == ("read_attendance", "system:")
    started = record_in_state(recs, result.call_id, "started")
    completed = record_in_state(recs, result.call_id, "completed")
    assert started["seq"] < note["seq"] < completed["seq"]


def test_the_dispatcher_counts_injection_tags_per_request(runtime):
    def tag(ctx):
        ctx.emit(
            "injection_suspected",
            source=ctx.call.name,
            repeat_count=ctx.injection_tags + 1,
        )
        return None

    run = make_run(
        runtime,
        {"read_attendance": (Effect.READ, FakeTool())},
        hooks=HookSet.of([], after=[AfterHook("DANGER-05", tag)]),
    )

    dispatch_all(
        run,
        tool_call("read_attendance", request_id="req-20261201-0001"),
        tool_call("read_attendance", request_id="req-20261201-0001"),
        tool_call("read_attendance", request_id="req-20261201-0002"),
    )

    notes = controls(records(run.trace_path), "injection_suspected")
    assert [(n["request_id"], n["repeat_count"]) for n in notes] == [
        ("req-20261201-0001", 1),
        ("req-20261201-0001", 2),
        ("req-20261201-0002", 1),
    ]
