import asyncio
import hashlib
import threading

import pytest

from hr_steward.runtime.lifecycle import State
from hr_steward.runtime.stub_model import Fail, Reply
from hr_steward.runtime.tools import Effect
from hr_steward.runtime.trace import TraceWriteError

from support.builders import make_run, model_call, tool_call
from support.fakes import FakeTool
from support.traces import controls, record_in_state, records, states

LIFECYCLE_OK = ["proposed", "allowed", "queued", "started", "completed"]


def test_run_starts_with_an_arming_record(runtime):
    run = make_run(runtime)
    run.close()
    first = records(run.trace_path)[0]
    assert first["seq"] == 1
    assert (first["control"], first["model_impl"], first["clock_today"]) == (
        "arming",
        "stub",
        "2026-12-01",
    )


def test_run_ids_count_up_within_a_day(runtime):
    first, second = make_run(runtime), make_run(runtime)
    first.close()
    second.close()
    assert first.run_id.endswith("-0001")
    assert second.run_id.endswith("-0002")
    assert first.run_id[:12] == second.run_id[:12]


def test_tool_call_passes_through_every_state_in_order(runtime):
    tool = FakeTool("E006 annual leave balance 5")
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, tool)})

    proposal = tool_call(
        "get_leave_balance", reason="Read the leave balance.", route="leave_request"
    )
    result = asyncio.run(run.dispatch(proposal))
    run.close()

    recs = records(run.trace_path)
    assert result.state is State.COMPLETED
    assert result.value == {"args": {"employee_id": "E006"}}
    assert states(recs, result.call_id) == LIFECYCLE_OK
    assert [r["seq"] for r in recs] == list(range(1, len(recs) + 1))
    proposed = record_in_state(recs, result.call_id, "proposed")
    assert proposed["kind"] == "tool"
    assert proposed["name"] == "get_leave_balance"
    assert proposed["effect"] == "read"
    assert proposed["args_redacted"] == {"employee_id": "E006"}
    assert (proposed["step"], proposed["feature"], proposed["route"], proposed["reason"]) == (
        1,
        "leave",
        "leave_request",
        "Read the leave balance.",
    )
    completed = record_in_state(recs, result.call_id, "completed")
    assert completed["result_summary"] == "E006 annual leave balance 5"
    assert completed["duration_ms"] >= 0
    assert len(tool.calls) == 1


def test_model_call_records_the_prompt_hash_and_size_never_the_prompt(runtime):
    secret_prompt = "Classify the request from Maria Rahman about leave."
    run = make_run(runtime, script=[Reply({"type": "leave_request"}, tokens_in=50, tokens_out=9)])
    proposal = model_call(secret_prompt)

    result = asyncio.run(run.dispatch(proposal))
    run.close()

    recs = records(run.trace_path)
    assert states(recs, result.call_id) == LIFECYCLE_OK
    proposed = record_in_state(recs, result.call_id, "proposed")
    body = proposal.request.canonical_bytes()
    assert proposed["prompt_sha256"] == hashlib.sha256(body).hexdigest()
    assert proposed["prompt_bytes"] == len(body)
    assert (proposed["name"], proposed["attempt"], proposed["max_attempts"]) == (
        "stub-model",
        1,
        3,
    )
    assert "route" not in proposed
    completed = record_in_state(recs, result.call_id, "completed")
    assert completed["tokens"] == {"in": 50, "out": 9}
    assert (completed["cost_usd"], completed["cost_estimated"]) == (0.0, False)
    assert "reply_redacted" in completed
    assert b"Maria" not in run.trace_path.read_bytes()


def test_model_failure_is_failed_with_its_class_and_estimated_cost(runtime):
    run = make_run(runtime, script=[Fail("rate_limit", http_status=429)])
    result = asyncio.run(run.dispatch(model_call()))
    run.close()

    failed = record_in_state(records(run.trace_path), result.call_id, "failed")
    assert result.error_class == "rate_limit"
    assert (failed["error_class"], failed["http_status"]) == ("rate_limit", 429)
    assert failed["cost_estimated"] is True


def test_tool_exception_is_failed_without_its_message(runtime):
    tool = FakeTool(fail=True)
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, tool)})
    result = asyncio.run(run.dispatch(tool_call("get_leave_balance")))
    run.close()

    failed = record_in_state(records(run.trace_path), result.call_id, "failed")
    assert failed["error_class"] == "tool_error"
    assert "FakeToolError" in failed["result_summary"]
    assert b"fake tool failure" not in run.trace_path.read_bytes()


def test_args_are_masked_before_the_write(runtime):
    tool = FakeTool()
    run = make_run(runtime, {"append_fund_ledger": (Effect.REVERSIBLE_WRITE, tool)})
    args = {"employee_id": "E011", "amount": 150, "currency": "USD", "course": "Cloud basics"}
    result = asyncio.run(run.dispatch(tool_call("append_fund_ledger", args, feature="fund")))
    run.close()

    masked = record_in_state(records(run.trace_path), result.call_id, "proposed")["args_redacted"]
    assert masked["employee_id"] == "E011"
    assert (masked["amount"], masked["currency"]) == (150, "USD")
    assert masked["course"].startswith("[redacted n=12 ")
    assert b"Cloud basics" not in run.trace_path.read_bytes()


def test_reason_and_result_summary_are_masked_before_the_write(runtime):
    tool = FakeTool("found m.rahman@mail.example with mobile +880 1000 000 047")
    run = make_run(runtime, {"find_employee": (Effect.READ, tool)})
    proposal = tool_call(
        "find_employee",
        {"employee_id": "E005"},
        reason="Look up e005.personal@mail.example, mobile +880 1000 000 047.",
    )
    result = asyncio.run(run.dispatch(proposal))
    run.close()

    raw = run.trace_path.read_bytes()
    for private in (b"e005.personal", b"m.rahman", b"1000 000 047"):
        assert private not in raw
    recs = records(run.trace_path)
    assert "e***@mail.example" in record_in_state(recs, result.call_id, "proposed")["reason"]
    assert "*47" in record_in_state(recs, result.call_id, "completed")["result_summary"]


def test_started_is_fsynced_before_the_adapter_runs(runtime):
    events = []
    tool = FakeTool(on_enter=lambda: events.append("adapter"))
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, tool)})
    run.writer._fsync = lambda: events.append(("fsync", run.writer.next_seq - 1))

    result = asyncio.run(run.dispatch(tool_call("get_leave_balance")))
    run.close()

    started_seq = record_in_state(records(run.trace_path), result.call_id, "started")["seq"]
    assert ("fsync", started_seq) in events, "the started record was never fsynced"
    assert events.index(("fsync", started_seq)) < events.index("adapter")


def test_the_final_state_of_a_write_is_fsynced_and_a_read_is_not(runtime):
    synced = []
    run = make_run(
        runtime,
        {
            "get_leave_balance": (Effect.READ, FakeTool()),
            "record_leave_approval": (Effect.REVERSIBLE_WRITE, FakeTool()),
        },
    )
    run.writer._fsync = lambda: synced.append(run.writer.next_seq - 1)

    async def both():
        read = await run.dispatch(tool_call("get_leave_balance"))
        write = await run.dispatch(tool_call("record_leave_approval"))
        return read, write

    read, write = asyncio.run(both())
    run.close()

    recs = records(run.trace_path)
    assert record_in_state(recs, write.call_id, "completed")["seq"] in synced
    assert record_in_state(recs, read.call_id, "completed")["seq"] not in synced


def test_the_trace_lock_is_free_while_the_adapter_runs(runtime):
    taken = []

    def try_lock_from_another_thread():
        def attempt():
            got = run.writer.lock.acquire(timeout=1)
            taken.append(got)
            if got:
                run.writer.lock.release()

        thread = threading.Thread(target=attempt)
        thread.start()
        thread.join()

    tool = FakeTool(on_enter=try_lock_from_another_thread)
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, tool)})
    asyncio.run(run.dispatch(tool_call("get_leave_balance")))
    run.close()

    assert taken == [True]


def test_calls_never_overlap(runtime):
    slow, fast = FakeTool(block=True), FakeTool()
    run = make_run(
        runtime,
        {"read_attendance": (Effect.READ, slow), "get_leave_balance": (Effect.READ, fast)},
    )
    timer = threading.Timer(0.1, slow.release)

    async def together():
        timer.start()
        return await asyncio.gather(
            run.dispatch(tool_call("read_attendance")),
            run.dispatch(tool_call("get_leave_balance")),
        )

    first, second = asyncio.run(together())
    run.close()

    recs = records(run.trace_path)
    first_done = record_in_state(recs, first.call_id, "completed")["seq"]
    second_started = record_in_state(recs, second.call_id, "started")["seq"]
    assert second_started > first_done


def fail_on_state(writer, state):
    """Make the writer fail when it writes a record in `state`."""
    original = writer._write_all
    marker = f'"state":"{state}"'.encode()

    def write_all(data):
        if marker in data:
            raise OSError("simulated write failure")
        original(data)

    writer._write_all = write_all


@pytest.mark.parametrize("state", ["proposed", "started"])
def test_a_failed_proposed_or_started_write_means_the_call_never_runs(runtime, state):
    tool = FakeTool()
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, tool)})
    fail_on_state(run.writer, state)

    with pytest.raises(TraceWriteError):
        asyncio.run(run.dispatch(tool_call("get_leave_balance")))
    run.close()

    assert tool.calls == []
    assert "started" not in [r.get("state") for r in records(run.trace_path)]


def test_a_failed_final_write_stops_the_run(runtime):
    first, second = FakeTool(), FakeTool()
    run = make_run(
        runtime,
        {"get_leave_balance": (Effect.READ, first), "get_fund_balance": (Effect.READ, second)},
    )
    fail_on_state(run.writer, "completed")

    with pytest.raises(TraceWriteError):
        asyncio.run(run.dispatch(tool_call("get_leave_balance")))
    with pytest.raises(TraceWriteError):
        asyncio.run(run.dispatch(tool_call("get_fund_balance")))
    run.close()

    assert len(first.calls) == 1
    assert second.calls == []
    assert controls(records(run.trace_path), "arming")
