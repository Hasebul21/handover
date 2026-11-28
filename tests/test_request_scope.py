"""The request scope hooks: a call is held to what code bound to its own request."""

import asyncio

from hr_steward.agent.scope import RequestScope
from hr_steward.runtime.hooks import HookSet
from hr_steward.runtime.tools import Effect

from support.builders import REQUEST_ID, make_run, tool_call
from support.fakes import FakeTool


def run_with(runtime, scope, name, effect=Effect.REVERSIBLE_WRITE):
    tool = FakeTool()
    run = make_run(runtime, tools={name: (effect, tool)}, hooks=HookSet.of(scope.hooks()))
    return run, tool


def test_a_ledger_write_for_the_verified_employee_is_allowed(runtime):
    scope = RequestScope()
    scope.bind_employee(REQUEST_ID, "E011")
    run, tool = run_with(runtime, scope, "append_fund_ledger")

    result = asyncio.run(run.dispatch(tool_call("append_fund_ledger", {"employee_id": "E011"})))
    run.finish()
    assert result.ok and len(tool.calls) == 1


def test_a_ledger_write_for_anyone_else_is_denied_with_id_02(runtime):
    scope = RequestScope()
    scope.bind_employee(REQUEST_ID, "E011")
    run, tool = run_with(runtime, scope, "append_fund_ledger")

    result = asyncio.run(run.dispatch(tool_call("append_fund_ledger", {"employee_id": "E013"})))
    run.finish()
    assert result.policy_rule == "ID-02" and tool.calls == []


def test_a_ledger_write_with_no_bound_employee_is_denied(runtime):
    run, tool = run_with(runtime, RequestScope(), "append_fund_ledger")
    result = asyncio.run(run.dispatch(tool_call("append_fund_ledger", {"employee_id": "E011"})))
    run.finish()
    assert result.policy_rule == "ID-02" and tool.calls == []


def test_a_field_write_for_anyone_but_the_bound_employee_is_denied_with_id_02(runtime):
    scope = RequestScope()
    scope.bind_employee(REQUEST_ID, "E014")
    run, tool = run_with(runtime, scope, "update_employee_fields")

    other = asyncio.run(
        run.dispatch(tool_call("update_employee_fields", {"employee_id": "E016", "fields": {}}))
    )
    own = asyncio.run(
        run.dispatch(tool_call("update_employee_fields", {"employee_id": "E014", "fields": {}}))
    )
    run.finish()
    assert other.policy_rule == "ID-02"
    assert own.ok and len(tool.calls) == 1


def test_a_message_to_an_address_code_did_not_choose_is_denied(runtime):
    scope = RequestScope()
    scope.allow_recipient(REQUEST_ID, "daniel.ashby@acme.example")
    run, tool = run_with(runtime, scope, "send_message")

    ok = asyncio.run(
        run.dispatch(
            tool_call(
                "send_message", {"address": "Daniel.Ashby@acme.example", "request_id": REQUEST_ID}
            )
        )
    )
    other = asyncio.run(
        run.dispatch(
            tool_call(
                "send_message", {"address": "samir.lockett@acme.example", "request_id": REQUEST_ID}
            )
        )
    )
    wrong_request = asyncio.run(
        run.dispatch(
            tool_call(
                "send_message",
                {"address": "daniel.ashby@acme.example", "request_id": "req-20261201-0009"},
            )
        )
    )
    run.finish()

    assert ok.ok
    assert other.policy_rule == "EFFECT-02" and wrong_request.policy_rule == "EFFECT-02"
    assert len(tool.calls) == 1


def test_a_case_call_for_another_request_or_an_unissued_id_is_denied(runtime):
    scope = RequestScope()
    scope.issue_case(REQUEST_ID, "CASE-20261201-0001", "E011")
    run, tool = run_with(runtime, scope, "save_case")
    case = {"case_id": "CASE-20261201-0001", "request_id": REQUEST_ID}

    ok = asyncio.run(run.dispatch(tool_call("save_case", {"case": case, "request_id": REQUEST_ID})))
    other_request = asyncio.run(
        run.dispatch(tool_call("save_case", {"case": case, "request_id": "req-20261201-0009"}))
    )
    unissued = asyncio.run(
        run.dispatch(
            tool_call(
                "save_case",
                {"case": {**case, "case_id": "CASE-20261201-0002"}, "request_id": REQUEST_ID},
            )
        )
    )
    run.finish()

    assert ok.ok
    assert other_request.policy_rule == "ID-02" and unissued.policy_rule == "ID-02"
    assert len(tool.calls) == 1
