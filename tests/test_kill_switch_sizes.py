"""The kill switch at three sizes: the run (STOP-01), a feature (STOP-02) and a tool (STOP-03).

A paused feature or a tool switched off denies its new calls at the dispatcher, ends its
queued calls where they wait without dispatching them, and cancels its active call where
the adapter allows. Calls of other features and tools go on. Each flip is acknowledged with
`switch_latency_ms`, from the flip to the last call it stopped, and the run summary lists
it. A switch denial is not a policy denial, so it never trips the denial fuses.
"""

import asyncio
from datetime import timedelta

from hr_steward.runtime.lifecycle import State
from hr_steward.runtime.switches import (
    SwitchError,
    read_switches,
    set_feature,
    set_tool,
    switch_command,
)
from hr_steward.runtime.tools import Effect
from hr_steward.runtime.trace import read_trace, utc_now

from support.builders import make_run, tool_call
from support.fakes import FakeTool
from support.rules import shipped_rules

CONTROL_TEST = "T-8, T-9, T-10 at three sizes"


def controls(path, name):
    return [r for r in read_trace(path).records if r.get("control") == name]


def last_state(path, call_id):
    return [r for r in read_trace(path).records if r.get("call_id") == call_id][-1]


def test_a_tool_switched_off_is_denied_at_the_dispatcher_and_not_counted_as_a_denial(runtime):
    real = FakeTool()
    run = make_run(runtime, tools={"get_fund_balance": (Effect.READ, real)}, rules=shipped_rules())
    run.dispatcher.load_switches({}, {"get_fund_balance": utc_now()})

    async def work():
        return [await run.dispatch(tool_call("get_fund_balance", step=n)) for n in range(1, 8)]

    results = asyncio.run(work())
    run.finish()
    assert real.calls == []
    assert all(r.state is State.DENIED and r.policy_rule == "STOP-03" for r in results)
    denied = last_state(run.trace_path, results[0].call_id)
    assert denied["switched"] is True and denied["decider"] == "STOP-03"
    assert "stop" not in denied
    assert run.dispatcher.paused is None  # seven switch denials, no denial fuse
    assert run.dispatcher.switched_rule("req-20261201-0001") == "STOP-03"


def test_pausing_a_feature_cancels_its_active_and_queued_calls_and_spares_others(runtime):
    blocked = FakeTool(block=True)
    other = FakeTool()
    run = make_run(
        runtime,
        tools={
            "get_fund_balance": (Effect.READ, blocked),
            "get_leave_balance": (Effect.READ, other),
        },
    )

    async def work():
        fund_active = run.dispatcher.propose(tool_call("get_fund_balance", feature="fund"))
        fund_queued = run.dispatcher.propose(tool_call("get_fund_balance", feature="fund", step=2))
        leave_queued = run.dispatcher.propose(
            tool_call("get_leave_balance", feature="leave", request_id="req-20261201-0002")
        )
        tasks = [
            asyncio.ensure_future(run.dispatcher.run_ticket(t))
            for t in (fund_active, fund_queued, leave_queued)
        ]
        while not blocked.entered.is_set():
            await asyncio.sleep(0.005)
        flipped = utc_now() - timedelta(milliseconds=5)
        run.dispatcher.apply_switches({"fund": flipped}, {})
        return await asyncio.gather(*tasks)

    active, queued, leave = asyncio.run(work())
    run.finish()
    assert active.state is State.CANCELLED and active.policy_rule == "STOP-02"
    assert blocked.was_cancelled
    assert queued.state is State.CANCELLED and len(blocked.calls) == 1
    history = [
        r["state"] for r in read_trace(run.trace_path).records if r.get("call_id") == queued.call_id
    ]
    assert "started" not in history
    assert leave.state is State.COMPLETED and len(other.calls) == 1
    (flip,) = controls(run.trace_path, "switch_flipped")
    assert flip["size"] == "feature" and flip["name"] == "fund" and flip["state"] == "paused"
    assert flip["active_call_ids"] == [active.call_id]
    assert flip["queued_call_ids"] == [queued.call_id]
    (ack,) = controls(run.trace_path, "switch_acknowledged")
    assert ack["switch_latency_ms"] >= 5 and ack["stopped_calls"] == 2
    assert ack["final_states"] == {"cancelled": 2} and ack["unconfirmed"] == []
    summary = read_trace(run.trace_path).records[-1]
    assert {"size": "feature", "name": "fund", "switch_latency_ms": ack["switch_latency_ms"]} in (
        summary["switch_latencies"]
    )


def test_a_resumed_feature_takes_new_calls_again(runtime):
    real = FakeTool()
    run = make_run(runtime, tools={"get_fund_balance": (Effect.READ, real)})

    async def work():
        run.dispatcher.apply_switches({"fund": utc_now()}, {})
        first = await run.dispatch(tool_call("get_fund_balance", feature="fund"))
        run.dispatcher.apply_switches({}, {})
        second = await run.dispatch(tool_call("get_fund_balance", feature="fund", step=2))
        return first, second

    first, second = asyncio.run(work())
    run.finish()
    assert first.state is State.DENIED and first.policy_rule == "STOP-02"
    assert second.state is State.COMPLETED and len(real.calls) == 1
    states = [r["state"] for r in controls(run.trace_path, "switch_flipped")]
    assert states == ["paused", "resumed"]


def test_a_stop_after_a_switch_does_not_ask_the_same_call_twice(runtime):
    blocked = FakeTool(block=True)
    run = make_run(runtime, tools={"get_fund_balance": (Effect.READ, blocked)})

    async def work():
        ticket = run.dispatcher.propose(tool_call("get_fund_balance", feature="fund"))
        task = asyncio.ensure_future(run.dispatcher.run_ticket(ticket))
        while not blocked.entered.is_set():
            await asyncio.sleep(0.005)
        run.dispatcher.apply_switches({}, {"get_fund_balance": utc_now()})
        run.request_stop("command")
        return await task

    result = asyncio.run(work())
    run.finish()
    assert result.state is State.CANCELLED and result.policy_rule == "STOP-03"
    assert controls(run.trace_path, "stop_acknowledged")[0]["unconfirmed"] == []


def test_the_switch_file_round_trip_and_unknown_names(tmp_path):
    traces = tmp_path / "traces"
    label, _, changed = set_feature(traces, "meeting", True)
    assert label == "meet" and changed
    _, _, changed = set_feature(traces, "meeting", True)
    assert not changed
    set_tool(traces, "append_fund_ledger", True)
    switches = read_switches(traces)
    assert set(switches.paused_features) == {"meet"}
    assert set(switches.tools_off) == {"append_fund_ledger"}
    set_feature(traces, "meeting", False)
    set_tool(traces, "append_fund_ledger", False)
    assert read_switches(traces).paused_features == {} == read_switches(traces).tools_off
    for bad in (lambda: set_feature(traces, "payroll", True), lambda: set_tool(traces, "x", True)):
        try:
            bad()
        except SwitchError:
            continue
        raise AssertionError("an unknown name was accepted")
    printed: list[str] = []
    assert switch_command(traces, "pause", "fund", out=printed.append) == 0
    assert printed[0].startswith("feature fund paused at ")
    assert switch_command(traces, "tool-off", "nope", out=printed.append) == 2
