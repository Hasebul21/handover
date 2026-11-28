"""Every call record names its effect, who it acts for, and what decided it (Step 6a).

`effect` is read, reversible_write or irreversible (a model call is read). `on_behalf_of`
is the sender, masked, or the HR user, and `system` when no request principal is bound.
`decider` is a rule ID or an HR user ID, present from the policy decision on: the denying
rule, EFFECT-01 for an allowed tool, BUDGET-01 for an allowed model call, the stop rule
after a stop, or the approving HR user.
"""

import asyncio

from hr_steward.runtime.stub_model import Reply
from hr_steward.runtime.tools import Effect
from hr_steward.runtime.trace import read_trace

from support.builders import REQUEST_ID, make_run, model_call, tool_call
from support.fakes import FakeTool

CONTROL_TEST = "T-19"


def call_records(path):
    return [r for r in read_trace(path).records if r["type"] == "call"]


def test_allowed_tool_and_model_calls_carry_effect_principal_and_decider(runtime):
    run = make_run(
        runtime,
        tools={
            "get_leave_balance": (Effect.READ, FakeTool()),
            "record_leave_approval": (Effect.REVERSIBLE_WRITE, FakeTool()),
        },
        script=[Reply({"route": "leave_request"})],
    )
    run.dispatcher.bind_principal(REQUEST_ID, "E021")

    async def work():
        await run.dispatch(model_call())
        await run.dispatch(tool_call("get_leave_balance"))
        await run.dispatch(tool_call("record_leave_approval", step=2))

    asyncio.run(work())
    run.finish()
    records = call_records(run.trace_path)
    assert records and all(r["on_behalf_of"] == "E021" for r in records)
    by_call: dict[str, list[dict]] = {}
    for r in records:
        by_call.setdefault(r["call_id"], []).append(r)
    model, read, write = by_call.values()
    assert {r["effect"] for r in model} == {"read"}
    assert {r["effect"] for r in read} == {"read"}
    assert {r["effect"] for r in write} == {"reversible_write"}
    for history, rule in ((model, "BUDGET-01"), (read, "EFFECT-01"), (write, "EFFECT-01")):
        assert "decider" not in history[0]  # proposed: nothing has decided yet
        assert all(r["decider"] == rule for r in history[1:])


def test_a_denied_call_names_the_denying_rule_and_an_unbound_request_is_system(runtime):
    run = make_run(runtime, tools={"wipe_records": (Effect.IRREVERSIBLE, FakeTool())})

    async def work():
        return await run.dispatch(tool_call("wipe_records"))

    result = asyncio.run(work())
    run.finish()
    records = [r for r in call_records(run.trace_path) if r["call_id"] == result.call_id]
    assert [r["state"] for r in records] == ["proposed", "denied"]
    assert records[-1]["decider"] == records[-1]["policy_rule"] == "EFFECT-01"
    assert all(r["effect"] == "irreversible" and r["on_behalf_of"] == "system" for r in records)


def test_an_approval_by_an_hr_user_is_the_decider(runtime):
    run = make_run(runtime, tools={"get_leave_balance": (Effect.READ, FakeTool())})

    async def work():
        await run.dispatch(tool_call("get_leave_balance", approved_by="E022"))

    asyncio.run(work())
    run.finish()
    records = call_records(run.trace_path)
    assert all(r["decider"] == "E022" for r in records[1:])


def test_a_stopped_queued_call_is_decided_by_the_stop_rule(runtime):
    run = make_run(runtime, tools={"get_leave_balance": (Effect.READ, FakeTool())})

    async def work():
        ticket = run.dispatcher.propose(tool_call("get_leave_balance"))
        run.request_stop("command")
        return ticket.call_id

    call_id = asyncio.run(work())
    run.finish()
    last = [r for r in call_records(run.trace_path) if r["call_id"] == call_id][-1]
    assert last["state"] == "cancelled" and last["decider"] == "STOP-01"
