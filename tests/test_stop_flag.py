"""The stop flag. After `stop_requested`, no call starts (T-10's core).

An active read is cancelled. Tier B's full cancel sequence is in tests/test_t8_t10_stop.py.
"""

import asyncio
import threading
import time

import pytest

from hr_steward.runtime.dispatcher import STOP_RULE, Dispatcher, _Active
from hr_steward.runtime.lifecycle import State
from hr_steward.runtime.stub_model import Reply
from hr_steward.runtime.tools import Effect

from support.builders import make_run, model_call, tool_call
from support.fakes import FakeTool
from support.traces import controls, record_in_state, records, states


def check_no_start_after_stop(recs):
    """Invariant 3: no `started` record has a seq above the first `stop_requested`."""
    stops = controls(recs, "stop_requested")
    assert stops, "no stop_requested record"
    stop_seq = stops[0]["seq"]
    late = [r["call_id"] for r in recs if r.get("state") == "started" and r["seq"] > stop_seq]
    assert late == [], f"calls started after the stop: {late}"


def wait_until(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise TimeoutError("condition not met")
        time.sleep(0.005)


def test_after_a_stop_every_new_call_is_denied_with_stop_01(runtime):
    tool = FakeTool()
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, tool)}, [Reply({"type": "x"})])
    assert run.request_stop("command") is True

    async def calls():
        return [
            await run.dispatch(tool_call("get_leave_balance")),
            await run.dispatch(model_call()),
        ]

    results = asyncio.run(calls())
    run.close()

    recs = records(run.trace_path)
    for result in results:
        assert result.state is State.DENIED and result.stop
        assert states(recs, result.call_id) == ["proposed", "denied"]
        denied = record_in_state(recs, result.call_id, "denied")
        assert (denied["policy_rule"], denied["rule_ids"], denied["stop"]) == (
            STOP_RULE,
            [STOP_RULE],
            True,
        )
    assert tool.calls == []
    assert run.dispatcher._model.calls == 0
    stop = controls(recs, "stop_requested")[0]
    assert stop["source"] == "command"
    assert stop["requested_at"].endswith("Z")
    assert (stop["active_call_ids"], stop["queued_call_ids"]) == ([], [])
    check_no_start_after_stop(recs)


def test_a_stop_from_another_thread_lands_during_an_active_call(runtime):
    active, waiting = FakeTool(block=True), FakeTool()
    run = make_run(
        runtime,
        {"read_attendance": (Effect.READ, active), "get_leave_balance": (Effect.READ, waiting)},
    )

    def stopper():
        active.entered.wait(2)
        wait_until(lambda: State.QUEUED in run.dispatcher.states().values())
        run.request_stop("stop_file")
        active.release()

    thread = threading.Thread(target=stopper)

    async def together():
        thread.start()
        return await asyncio.gather(
            run.dispatch(tool_call("read_attendance")),
            run.dispatch(tool_call("get_leave_balance")),
        )

    first, second = asyncio.run(together())
    thread.join()
    run.close()

    recs = records(run.trace_path)
    stop = controls(recs, "stop_requested")[0]
    assert stop["active_call_ids"] == [first.call_id]
    assert stop["queued_call_ids"] == [second.call_id]
    assert states(recs, second.call_id) == ["proposed", "allowed", "queued", "cancelled"]
    cancelled = record_in_state(recs, second.call_id, "cancelled")
    assert (cancelled["stop"], cancelled["policy_rule"]) == (True, STOP_RULE)
    assert waiting.calls == []
    # Tier B cancels an active read: cancel_requested, then cancelled once the task ended.
    assert first.state is State.CANCELLED
    assert states(recs, first.call_id)[-2:] == ["cancel_requested", "cancelled"]
    check_no_start_after_stop(recs)


def test_a_stop_between_the_stop_check_and_the_started_write_waits_for_the_lock(
    runtime, monkeypatch
):
    tool = FakeTool()
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, tool)})
    in_window = threading.Event()
    original_record = Dispatcher._record

    def slow_started(self, call_id, state, **fields):
        if state is State.STARTED:
            in_window.set()
            time.sleep(0.2)  # the stop thread tries to stop inside this window
        return original_record(self, call_id, state, **fields)

    monkeypatch.setattr(Dispatcher, "_record", slow_started)
    stopper = threading.Thread(target=lambda: (in_window.wait(2), run.request_stop("command")))
    stopper.start()
    result = asyncio.run(run.dispatch(tool_call("get_leave_balance")))
    stopper.join()
    run.close()

    recs = records(run.trace_path)
    started = record_in_state(recs, result.call_id, "started")["seq"]
    assert controls(recs, "stop_requested")[0]["seq"] > started
    check_no_start_after_stop(recs)


def test_check_no_start_after_stop_fails_without_the_gate_lock(runtime, monkeypatch):
    """The check above can fail: remove the lock from the gate and the race shows."""

    def gate_without_lock(self, call_id, recheck, waiter, cancellable=True):
        self._waiting.pop(call_id, None)
        if self._stop is not None:
            raise AssertionError("not reached in this test")
        in_window.set()
        time.sleep(0.2)
        self._record(call_id, State.STARTED, fsync=True)
        self._active[call_id] = _Active(waiter.loop, cancellable, asyncio.Event())

    tool = FakeTool()
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, tool)})
    in_window = threading.Event()
    monkeypatch.setattr(Dispatcher, "_start_gate", gate_without_lock)
    stopper = threading.Thread(target=lambda: (in_window.wait(2), run.request_stop("command")))
    stopper.start()
    asyncio.run(run.dispatch(tool_call("get_leave_balance")))
    stopper.join()
    run.close()

    with pytest.raises(AssertionError):
        check_no_start_after_stop(records(run.trace_path))


def test_a_stop_is_recorded_once(runtime):
    run = make_run(runtime)
    assert run.request_stop("command") is True
    assert run.request_stop("stop_file") is False
    run.close()
    assert len(controls(records(run.trace_path), "stop_requested")) == 1


def test_an_unknown_stop_source_is_rejected(runtime):
    run = make_run(runtime)
    with pytest.raises(ValueError):
        run.request_stop("model")
    run.close()
    assert run.dispatcher.stop is None
