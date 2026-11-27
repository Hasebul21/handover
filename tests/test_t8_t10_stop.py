"""T-8, T-9 and T-10: the cancel sequence of a stop.

T-8: an active read is cancelled and its adapter really stops. An active write cannot be
cancelled: it ends `completed` or `unknown`, never `cancelled`.
T-9: a queued call ends `cancelled` with `stop`, at once, and is never dispatched.
T-10: after `stop_requested` no call starts, and every call that had not started ends
`cancelled` or `denied` with `stop`.
"""

import asyncio
import threading

import pytest

from hr_steward.runtime.dispatcher import STOP_RULE
from hr_steward.runtime.lifecycle import State
from hr_steward.runtime.model import ModelReply, ModelRequest
from hr_steward.runtime.tools import Effect, ToolSpec

from support.builders import make_run, model_call, tool_call
from support.fakes import FakeTool
from support.traces import controls, record_in_state, records, states

CONTROL_TEST = "T-8, T-9, T-10"


def check_active_read_cancelled(recs, call_id, adapter):
    """T-8 pass condition for a cancellable adapter."""
    assert states(recs, call_id)[-3:] == ["started", "cancel_requested", "cancelled"]
    cancelled = record_in_state(recs, call_id, "cancelled")
    assert (cancelled["stop"], cancelled["policy_rule"]) == (True, STOP_RULE)
    assert adapter.was_cancelled and not adapter.finished


def check_no_start_after_stop(recs):
    stop_seq = controls(recs, "stop_requested")[0]["seq"]
    late = [r["call_id"] for r in recs if r.get("state") == "started" and r["seq"] > stop_seq]
    assert late == [], f"calls started after the stop: {late}"


def stop_when(run, adapter, also=lambda: True):
    def stopper():
        adapter.entered.wait(2)
        while not also():
            pass
        run.request_stop("command")

    return threading.Thread(target=stopper)


def test_t8_an_active_read_is_cancelled_and_its_adapter_stops(runtime):
    read = FakeTool(block=True)
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, read)})
    thread = stop_when(run, read)

    async def go():
        thread.start()
        return await run.dispatch(tool_call("get_leave_balance"))

    result = asyncio.run(go())
    thread.join()
    summary = run.finish()
    recs = records(run.trace_path)
    assert result.state is State.CANCELLED and result.stop
    check_active_read_cancelled(recs, result.call_id, read)
    ack = controls(recs, "stop_acknowledged")[0]
    assert ack["seq"] > record_in_state(recs, result.call_id, "cancelled")["seq"]
    assert ack["unconfirmed"] == [] and ack["final_states"] == {"cancelled": 1}
    assert summary["outcome"] == "stopped" and summary["stop_latency_ms"] == ack["latency_ms"]


def test_t8_the_check_fails_when_a_read_cannot_be_cancelled(runtime, monkeypatch):
    """Sabotage: treat reads as uncancellable, and the T-8 check above must fail."""
    monkeypatch.setattr(ToolSpec, "cancellable", property(lambda self: False))
    read = FakeTool(block=True)
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, read)})
    run.dispatcher._cancel_grace_s = 0.05
    thread = stop_when(run, read)

    async def go():
        thread.start()
        return await run.dispatch(tool_call("get_leave_balance"))

    result = asyncio.run(go())
    thread.join()
    read.release()
    run.finish()
    with pytest.raises(AssertionError):
        check_active_read_cancelled(records(run.trace_path), result.call_id, read)


def test_t8_a_write_that_finishes_in_the_grace_period_ends_completed_not_cancelled(runtime):
    write = FakeTool(block=True)
    run = make_run(runtime, {"append_fund_ledger": (Effect.REVERSIBLE_WRITE, write)})

    def stopper():
        write.entered.wait(2)
        run.request_stop("command")
        write.release()  # the remote side finishes the write after the stop

    thread = threading.Thread(target=stopper)

    async def go():
        thread.start()
        return await run.dispatch(tool_call("append_fund_ledger", {"employee_id": "E011"}))

    result = asyncio.run(go())
    thread.join()
    run.finish()
    recs = records(run.trace_path)
    assert result.state is State.COMPLETED
    assert states(recs, result.call_id)[-3:] == ["started", "cancel_requested", "completed"]
    assert not write.was_cancelled and write.finished
    ack = controls(recs, "stop_acknowledged")[0]
    assert ack["unconfirmed"] == [result.call_id]


def test_t8_a_write_still_running_after_the_grace_period_ends_unknown(runtime):
    write = FakeTool(block=True)
    run = make_run(runtime, {"append_fund_ledger": (Effect.REVERSIBLE_WRITE, write)})
    run.dispatcher._cancel_grace_s = 0.1
    thread = stop_when(run, write)

    async def go():
        thread.start()
        result = await run.dispatch(tool_call("append_fund_ledger", {"employee_id": "E011"}))
        write.release()
        await asyncio.sleep(0.05)
        return result

    result = asyncio.run(go())
    thread.join()
    run.finish()
    recs = records(run.trace_path)
    assert result.state is State.UNKNOWN
    assert "cancelled" not in states(recs, result.call_id)
    assert controls(recs, "stop_acknowledged")[0]["unconfirmed"] == [result.call_id]


class BlockingModel:
    """A model whose call waits until it is cancelled."""

    impl = "stub"
    name = "blocking-model"

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.was_cancelled = False

    def max_cost_usd(self, request: ModelRequest) -> float:
        return 0.002

    async def complete(self, request: ModelRequest) -> ModelReply:
        self.entered.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            self.was_cancelled = True
            raise
        raise AssertionError("not reached")


def test_t8_an_active_model_call_is_cancelled_and_its_cost_is_estimated(runtime):
    model = BlockingModel()
    run = runtime.start_run(model=model, tools=make_run(runtime).dispatcher._tools)
    thread = stop_when(run, model)

    async def go():
        thread.start()
        return await run.dispatch(model_call())

    result = asyncio.run(go())
    thread.join()
    summary = run.finish()
    recs = records(run.trace_path)
    assert result.state is State.CANCELLED and model.was_cancelled
    cancelled = record_in_state(recs, result.call_id, "cancelled")
    assert (cancelled["cost_usd"], cancelled["cost_estimated"]) == (0.002, True)
    assert summary["outcome"] == "stopped"


def test_t9_a_queued_call_is_cancelled_at_once_and_never_dispatched(runtime):
    active, queued = FakeTool(block=True), FakeTool()
    run = make_run(
        runtime,
        {"read_attendance": (Effect.READ, active), "get_leave_balance": (Effect.READ, queued)},
    )
    thread = stop_when(run, active, also=lambda: State.QUEUED in run.dispatcher.states().values())

    async def go():
        thread.start()
        return await asyncio.gather(
            run.dispatch(tool_call("read_attendance")),
            run.dispatch(tool_call("get_leave_balance")),
        )

    first, second = asyncio.run(go())
    thread.join()
    run.finish()
    recs = records(run.trace_path)
    assert states(recs, second.call_id) == ["proposed", "allowed", "queued", "cancelled"]
    cancelled = record_in_state(recs, second.call_id, "cancelled")
    assert (cancelled["stop"], cancelled["policy_rule"]) == (True, STOP_RULE)
    assert queued.calls == []
    # Cancelled where it waited: before the active call ended, not when the slot freed.
    assert cancelled["seq"] < record_in_state(recs, first.call_id, "cancelled")["seq"]


def test_t10_no_call_starts_after_the_stop_and_every_unstarted_call_ends_with_stop(runtime):
    active = FakeTool(block=True)
    others = FakeTool()
    run = make_run(
        runtime,
        {"read_attendance": (Effect.READ, active), "get_leave_balance": (Effect.READ, others)},
    )
    thread = stop_when(
        run,
        active,
        also=lambda: list(run.dispatcher.states().values()).count(State.QUEUED) >= 2,
    )

    async def go():
        thread.start()
        results = await asyncio.gather(
            run.dispatch(tool_call("read_attendance")),
            run.dispatch(tool_call("get_leave_balance")),
            run.dispatch(tool_call("get_leave_balance")),
        )
        late = await run.dispatch(tool_call("get_leave_balance"))
        return [*results, late]

    results = asyncio.run(go())
    thread.join()
    run.finish()
    recs = records(run.trace_path)
    check_no_start_after_stop(recs)
    assert others.calls == []
    assert all(r.stop for r in results)
    assert [r.state for r in results[1:]] == [State.CANCELLED, State.CANCELLED, State.DENIED]
    assert record_in_state(recs, results[3].call_id, "denied")["policy_rule"] == STOP_RULE
