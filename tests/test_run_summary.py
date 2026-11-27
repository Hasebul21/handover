import asyncio

import pytest

from hr_steward.runtime.stub_model import Fail, Reply
from hr_steward.runtime.tools import Effect
from hr_steward.runtime.trace import TraceWriteError

from support.builders import make_run, model_call, tool_call
from support.fakes import FakeTool
from support.traces import controls, records, states


def test_summary_counts_calls_denials_and_cost(runtime):
    run = make_run(
        runtime,
        {
            "get_leave_balance": (Effect.READ, FakeTool()),
            "pay_out": (Effect.IRREVERSIBLE, FakeTool()),
        },
        [
            Fail("timeout", tokens_in=40, cost_usd=0.0004),
            Reply({"type": "leave_request"}, cost_usd=0.0021),
        ],
    )

    async def calls():
        await run.dispatch(tool_call("get_leave_balance"))
        await run.dispatch(tool_call("pay_out"))
        failed = await run.dispatch(model_call())
        await run.dispatch(model_call(retry_of=failed.call_id, attempt=2))

    asyncio.run(calls())
    summary = run.finish()

    recs = records(run.trace_path)
    assert recs[-1] == summary
    assert summary["control"] == "run_summary"
    assert summary["outcome"] == "completed"
    assert summary["calls_by_state"] == {"completed": 2, "denied": 1, "failed": 1}
    assert summary["denials_by_rule"] == {"EFFECT-01": 1}
    assert (summary["model_calls"], summary["retries"], summary["started_calls"]) == (2, 1, 3)
    assert summary["cost_usd"] == pytest.approx(0.0025)
    assert summary["cost_estimated_usd"] == pytest.approx(0.0004)
    assert (summary["recovered"], summary["breaker_opened"]) == (False, False)
    assert summary["duration_ms"] >= 0
    for absent in ("stop_latency_ms", "cause", "rules_hash", "transport_count", "reconciled"):
        assert absent not in summary
    distinct_calls = {r["call_id"] for r in recs if r["type"] == "call"}
    assert sum(summary["calls_by_state"].values()) == len(distinct_calls)


def test_summary_is_fsynced(runtime):
    run = make_run(runtime)
    synced = []
    run.writer._fsync = lambda: synced.append(run.writer.next_seq - 1)
    summary = run.finish()
    assert summary["seq"] in synced


def test_a_stopped_run_acknowledges_the_stop_and_ends_stopped(runtime):
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, FakeTool())})
    asyncio.run(run.dispatch(tool_call("get_leave_balance")))
    run.request_stop("command")
    asyncio.run(run.dispatch(tool_call("get_leave_balance")))
    summary = run.finish(outcome="completed")

    recs = records(run.trace_path)
    ack = controls(recs, "stop_acknowledged")
    assert len(ack) == 1
    # Nothing was active or queued, so the stop is acknowledged at once, before the summary.
    stop_seq = controls(recs, "stop_requested")[0]["seq"]
    assert stop_seq < ack[0]["seq"] < summary["seq"]
    assert (summary["outcome"], summary["cause"], summary["rule_ids"]) == (
        "stopped",
        "stop",
        ["STOP-01"],
    )
    assert summary["stop_latency_ms"] == ack[0]["latency_ms"] >= 0
    assert summary["denials_by_rule"] == {"STOP-01": 1}


def test_a_call_with_no_final_state_ends_unknown(runtime):
    tool = FakeTool(block=True)
    run = make_run(runtime, {"read_attendance": (Effect.READ, tool)})

    async def cancel_mid_call():
        task = asyncio.create_task(run.dispatch(tool_call("read_attendance")))
        while not tool.entered.is_set():
            await asyncio.sleep(0.005)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return next(iter(run.dispatcher.states()))

    call_id = asyncio.run(cancel_mid_call())
    summary = run.finish(outcome="failed", cause="tool_error")

    recs = records(run.trace_path)
    assert states(recs, call_id)[-2:] == ["started", "unknown"]
    assert summary["calls_by_state"] == {"unknown": 1}
    assert (summary["outcome"], summary["cause"]) == ("failed", "tool_error")


def test_a_run_finishes_once_and_takes_no_calls_after(runtime):
    tool = FakeTool()
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, tool)})
    run.finish()
    with pytest.raises(RuntimeError):
        run.finish()
    with pytest.raises(TraceWriteError):
        asyncio.run(run.dispatch(tool_call("get_leave_balance")))
    assert tool.calls == []
    assert len(controls(records(run.trace_path), "run_summary")) == 1


def test_an_unknown_run_outcome_is_rejected(runtime):
    run = make_run(runtime)
    with pytest.raises(ValueError):
        run.finish(outcome="cancelled")
    run.close()
