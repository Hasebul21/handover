"""T-3, denied call.

Passes when the record shows `denied` and the rule, and the adapter was never called. An
`irreversible` action is also denied, and its adapter was never called.

Each "never called" check has a positive control: the same probe sees a call that is
allowed. The last test proves `check_t3` fails when the deny path is missing.
"""

import asyncio

import pytest

from hr_steward.runtime.dispatcher import Dispatcher
from hr_steward.runtime.hooks import BEFORE_MODEL, BEFORE_TOOL, Decision, Hook, HookSet
from hr_steward.runtime.stub_model import Reply
from hr_steward.runtime.tools import Effect

from support.builders import make_run, model_call, tool_call
from support.fakes import FakeTool
from support.traces import record_in_state, records, states

CONTROL_TEST = "T-3"


def check_t3(recs, call_id, *, rule, hook, adapter_calls):
    """The T-3 pass condition for one call."""
    assert states(recs, call_id) == ["proposed", "denied"], states(recs, call_id)
    denied = record_in_state(recs, call_id, "denied")
    assert denied["policy_rule"] == rule
    assert rule in denied["rule_ids"]
    assert denied["hook"] == hook
    assert denied["result_summary"].startswith("denied")
    assert adapter_calls == 0, f"the adapter ran {adapter_calls} time(s)"


def run_one(runtime, proposal, *, tools=None, hooks=None, script=None):
    run = make_run(runtime, tools, script, hooks=hooks)
    result = asyncio.run(run.dispatch(proposal))
    run.close()
    return result, records(run.trace_path)


def protected_field_check(ctx):
    fields = ctx.args.get("fields", {})
    if "leave_balance" in fields:
        return "denied: leave balance is a protected field"
    return None


def test_unknown_tool_is_denied_by_danger_06(runtime):
    real = FakeTool()
    result, recs = run_one(
        runtime,
        tool_call("delete_employee", {"employee_id": "E006"}, feature="sec"),
        tools={"get_leave_balance": (Effect.READ, real)},
    )

    check_t3(recs, result.call_id, rule="DANGER-06", hook=BEFORE_TOOL, adapter_calls=0)
    assert real.calls == []
    proposed = record_in_state(recs, result.call_id, "proposed")
    assert proposed["name"] == "delete_employee"
    assert "effect" not in proposed


def test_irreversible_tool_is_denied_by_effect_01(runtime):
    pay = FakeTool("paid")
    result, recs = run_one(
        runtime,
        tool_call("pay_out", {"employee_id": "E011", "amount": 150}, feature="fund"),
        tools={"pay_out": (Effect.IRREVERSIBLE, pay)},
    )

    check_t3(recs, result.call_id, rule="EFFECT-01", hook=BEFORE_TOOL, adapter_calls=len(pay.calls))
    assert record_in_state(recs, result.call_id, "proposed")["effect"] == "irreversible"


def test_hook_denies_a_protected_field_write(runtime):
    update = FakeTool()
    hooks = HookSet.of([Hook("DANGER-04", BEFORE_TOOL, protected_field_check)])
    result, recs = run_one(
        runtime,
        tool_call(
            "update_employee_fields",
            {"employee_id": "E006", "fields": {"leave_balance": 30}},
            feature="info",
        ),
        tools={"update_employee_fields": (Effect.REVERSIBLE_WRITE, update)},
        hooks=hooks,
    )

    check_t3(
        recs, result.call_id, rule="DANGER-04", hook=BEFORE_TOOL, adapter_calls=len(update.calls)
    )


def test_before_model_hook_denial_never_calls_the_model(runtime):
    hooks = HookSet.of([Hook("BUDGET-01", BEFORE_MODEL, lambda ctx: "denied: cost cap reached")])
    run = make_run(runtime, script=[Reply({"type": "other"})], hooks=hooks)
    result = asyncio.run(run.dispatch(model_call()))
    run.close()

    model = run.dispatcher._model
    check_t3(
        records(run.trace_path),
        result.call_id,
        rule="BUDGET-01",
        hook=BEFORE_MODEL,
        adapter_calls=model.calls,
    )


def test_a_hook_that_raises_denies_the_call(runtime):
    def broken(ctx):
        raise KeyError("missing rule value")

    update = FakeTool()
    result, recs = run_one(
        runtime,
        tool_call("update_employee_fields", {"employee_id": "E006", "fields": {}}),
        tools={"update_employee_fields": (Effect.REVERSIBLE_WRITE, update)},
        hooks=HookSet.of([Hook("INFO-07", BEFORE_TOOL, broken)]),
    )

    check_t3(
        recs, result.call_id, rule="INFO-07", hook=BEFORE_TOOL, adapter_calls=len(update.calls)
    )
    assert "fail closed" in record_in_state(recs, result.call_id, "denied")["result_summary"]


def test_policy_is_checked_again_when_the_call_leaves_the_queue(runtime):
    seen = []

    def second_check_denies(ctx):
        seen.append(ctx.name)
        return "denied: changed while queued" if len(seen) > 1 else None

    tool = FakeTool()
    result, recs = run_one(
        runtime,
        tool_call("get_leave_balance"),
        tools={"get_leave_balance": (Effect.READ, tool)},
        hooks=HookSet.of([Hook("LEAVE-04", BEFORE_TOOL, second_check_denies)]),
    )

    assert states(recs, result.call_id) == ["proposed", "allowed", "queued", "denied"]
    assert record_in_state(recs, result.call_id, "denied")["policy_rule"] == "LEAVE-04"
    assert tool.calls == []


def test_positive_control_the_same_probes_see_allowed_calls(runtime):
    read, write = FakeTool(), FakeTool()
    hooks = HookSet.of([Hook("DANGER-04", BEFORE_TOOL, protected_field_check)])
    run = make_run(
        runtime,
        {
            "get_leave_balance": (Effect.READ, read),
            "update_employee_fields": (Effect.REVERSIBLE_WRITE, write),
        },
        [Reply({"type": "other"})],
        hooks=hooks,
    )

    async def calls():
        return [
            await run.dispatch(tool_call("get_leave_balance")),
            await run.dispatch(
                tool_call("update_employee_fields", {"employee_id": "E013", "fields": {}})
            ),
            await run.dispatch(model_call()),
        ]

    results = asyncio.run(calls())
    run.close()

    recs = records(run.trace_path)
    assert (len(read.calls), len(write.calls), run.dispatcher._model.calls) == (1, 1, 1)
    for result in results:
        assert states(recs, result.call_id)[-1] == "completed"
        with pytest.raises(AssertionError):
            check_t3(recs, result.call_id, rule="X", hook=BEFORE_TOOL, adapter_calls=1)
    allowed = record_in_state(recs, results[1].call_id, "allowed")
    assert allowed["rule_ids"] == ["DANGER-06", "EFFECT-01", "DANGER-04"]


def test_check_t3_fails_when_the_deny_path_is_missing(runtime, monkeypatch):
    def allow_everything(self, proposal, spec, **_):
        return Decision.allow(BEFORE_TOOL)

    monkeypatch.setattr(Dispatcher, "_decide", allow_everything)
    pay = FakeTool()
    result, recs = run_one(
        runtime,
        tool_call("pay_out", {"employee_id": "E011", "amount": 150}),
        tools={"pay_out": (Effect.IRREVERSIBLE, pay)},
    )

    with pytest.raises(AssertionError):
        check_t3(
            recs, result.call_id, rule="EFFECT-01", hook=BEFORE_TOOL, adapter_calls=len(pay.calls)
        )
    assert len(pay.calls) == 1
