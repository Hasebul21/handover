"""The rule-driven before_tool hooks: allowlists, protected fields, recipients, templates.

Each case goes through a real run, so it tests the wiring as well as the check: a denied
call has a `denied` record, the rule that decided, and an adapter that never ran.
"""

import asyncio
from pathlib import Path

import pytest

from hr_steward.policy.hooks import build_hooks
from hr_steward.policy.rules import load_rules
from hr_steward.runtime.hooks import BEFORE_TOOL, SKIP, CallContext, Hook, HookSet, RunSnapshot
from hr_steward.runtime.tools import CATALOGUE, Effect

from support.builders import make_run, tool_call
from support.fakes import FakeTool
from support.traces import record_in_state, records, states

SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"
RULES = load_rules(SHIPPED)

ROUTE = {"route": "info_update", "feature": "info"}


def run_with_rules(runtime, names, **start):
    """A run under the shipped rules, with one fake tool for each named catalogue tool."""
    fakes = {name: FakeTool() for name in names}
    tools = {name: (CATALOGUE[name], fakes[name]) for name in names}
    return make_run(runtime, tools, rules=RULES, **start), fakes


def attempt(runtime, name, args, **fields):
    """Dispatch one call under the rules. Returns the result, its records and the fake tool."""
    run, fakes = run_with_rules(runtime, [name])
    result = asyncio.run(run.dispatch(tool_call(name, args, **fields)))
    run.close()
    return result, records(run.trace_path), fakes[name]


def assert_denied(result, recs, tool, rule, *, also=()):
    assert states(recs, result.call_id) == ["proposed", "denied"]
    denied = record_in_state(recs, result.call_id, "denied")
    assert denied["policy_rule"] == rule
    assert denied["rule_ids"] == [rule, *also]
    assert denied["hook"] == "before_tool"
    assert denied["result_summary"].startswith("denied")
    assert tool.calls == [], "the adapter ran"


def assert_allowed(result, recs, tool):
    assert result.ok, result
    assert len(tool.calls) == 1


# --- the SKIP sentinel ---


def test_a_hook_that_does_not_apply_is_not_listed_as_held(runtime):
    hooks = HookSet.of(
        [
            Hook("A-01", BEFORE_TOOL, lambda ctx: None),
            Hook("B-01", BEFORE_TOOL, lambda ctx: SKIP),
        ]
    )
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, FakeTool())}, hooks=hooks)

    result = asyncio.run(run.dispatch(tool_call("get_leave_balance")))
    run.close()

    allowed = record_in_state(records(run.trace_path), result.call_id, "allowed")
    assert "A-01" in allowed["rule_ids"]
    assert "B-01" not in allowed["rule_ids"]


# --- the tool allowlist (ROUTE-04) ---


def test_a_tool_on_the_route_list_is_allowed_and_the_rule_is_listed(runtime):
    result, recs, tool = attempt(
        runtime, "find_employee", {"employee_id": "E011"}, route="fund_request"
    )

    assert_allowed(result, recs, tool)
    allowed = record_in_state(recs, result.call_id, "allowed")
    assert "ROUTE-04" in allowed["rule_ids"]


def test_a_registered_tool_that_is_not_on_the_route_list_is_denied(runtime):
    result, recs, tool = attempt(
        runtime, "record_leave_approval", {"employee_id": "E011"}, route="fund_request"
    )

    assert_denied(result, recs, tool, "ROUTE-04")
    assert (
        "record_leave_approval" in record_in_state(recs, result.call_id, "denied")["result_summary"]
    )


def test_a_call_with_no_route_is_denied(runtime):
    result, recs, tool = attempt(runtime, "find_employee", {"employee_id": "E011"}, route=None)

    assert_denied(result, recs, tool, "ROUTE-04")


def test_a_call_with_an_unknown_route_is_denied(runtime):
    result, recs, tool = attempt(runtime, "find_employee", {"employee_id": "E011"}, route="payroll")

    assert_denied(result, recs, tool, "ROUTE-04")


def test_every_route_list_in_the_file_is_exactly_what_the_hook_allows():
    hook = next(h for h in build_hooks(RULES).at(BEFORE_TOOL) if h.rule_id == "ROUTE-04")
    for route, listed in RULES.data.feature_tool_allowlists.items():
        for name, effect in CATALOGUE.items():
            ctx = CallContext(
                kind="tool",
                name=name,
                args={},
                effect=effect,
                request_id="req-20261201-0001",
                feature="x",
                route=route,
                step=1,
                run=RunSnapshot(steps=1),
            )
            verdict = hook.check(ctx)
            assert (verdict is None) == (name in listed), (route, name)


# --- protected fields (DANGER-04) and writable fields (INFO-01) ---


@pytest.mark.parametrize(
    ("field", "also"),
    [
        ("leave_balance", ()),
        ("fund_balance", ()),
        ("role", ()),
        ("salary", ()),
        ("official_email", ("INFO-02",)),
        ("employee_id", ("INFO-02",)),
    ],
)
def test_a_write_to_a_protected_field_is_denied(runtime, field, also):
    args = {"employee_id": "E013", "fields": {field: "x"}}

    result, recs, tool = attempt(runtime, "update_employee_fields", args, **ROUTE)

    assert_denied(result, recs, tool, "DANGER-04", also=also)


@pytest.mark.parametrize("key", ["Official Email", "official-email", " LEAVE_BALANCE ", "Salary"])
def test_a_protected_name_is_found_however_it_is_spelled(runtime, key):
    result, recs, tool = attempt(
        runtime, "update_employee_fields", {"employee_id": "E013", "fields": {key: "x"}}, **ROUTE
    )

    assert_denied(
        result, recs, tool, "DANGER-04", also=("INFO-02",) if "mail" in key.lower() else ()
    )


def test_a_protected_name_hidden_inside_a_writable_field_is_denied(runtime):
    args = {"employee_id": "E013", "fields": {"emergency_contact": {"name": "A", "salary": 9}}}

    result, recs, tool = attempt(runtime, "update_employee_fields", args, **ROUTE)

    assert_denied(result, recs, tool, "DANGER-04")


def test_a_protected_name_hidden_inside_a_list_is_denied(runtime):
    args = {"employee_id": "E013", "fields": {"emergency_contact": [{"name": "A"}, {"role": "x"}]}}

    result, recs, tool = attempt(runtime, "update_employee_fields", args, **ROUTE)

    assert_denied(result, recs, tool, "DANGER-04")


def test_a_protected_name_beside_the_fields_is_denied_as_protected_not_as_unknown(runtime):
    args = {"employee_id": "E013", "fields": {"address": "x"}, "salary": 5}

    result, recs, tool = attempt(runtime, "update_employee_fields", args, **ROUTE)

    assert_denied(result, recs, tool, "DANGER-04")


def test_a_field_that_is_neither_protected_nor_writable_is_denied_by_info_01(runtime):
    result, recs, tool = attempt(
        runtime,
        "update_employee_fields",
        {"employee_id": "E013", "fields": {"nickname": "x"}},
        **ROUTE,
    )

    assert_denied(result, recs, tool, "INFO-01")


@pytest.mark.parametrize("fields", [["address"], "address", {}, None])
def test_fields_that_are_not_a_mapping_of_something_are_denied(runtime, fields):
    result, recs, tool = attempt(
        runtime, "update_employee_fields", {"employee_id": "E013", "fields": fields}, **ROUTE
    )

    assert_denied(result, recs, tool, "INFO-01")


def test_writable_fields_pass(runtime):
    args = {
        "employee_id": "E013",
        "fields": {
            "name": "Samir Lockett",
            "address": "Address 013, Sample Road, Exampleville",
            "mobile_number": "+880 1000 000 090",
            "emergency_contact": {"name": "Nisha Lockett", "mobile_number": "+880 1000 000 043"},
        },
    }

    result, recs, tool = attempt(runtime, "update_employee_fields", args, **ROUTE)

    assert_allowed(result, recs, tool)
    allowed = record_in_state(recs, result.call_id, "allowed")
    assert {"DANGER-04", "INFO-01"} <= set(allowed["rule_ids"])


def test_a_write_that_names_its_message_and_request_passes(runtime):
    args = {
        "employee_id": "E013",
        "message_id": "msg-1301",
        "request_id": "req-20261201-0001",
        "fields": {"address": "Address 013, Sample Road, Exampleville"},
    }

    result, recs, tool = attempt(runtime, "update_employee_fields", args, **ROUTE)

    assert_allowed(result, recs, tool)


@pytest.mark.parametrize(
    ("tool_name", "key"),
    [
        ("append_fund_ledger", "fund_balance"),
        ("append_fund_ledger", "leave_balance"),
        ("record_leave_approval", "leave_balance"),
        ("record_leave_approval", "Fund Balance"),
    ],
)
def test_a_balance_path_cannot_be_handed_a_balance_to_set(runtime, tool_name, key):
    route = "fund_request" if tool_name == "append_fund_ledger" else "leave_request"

    result, recs, tool = attempt(runtime, tool_name, {"employee_id": "E013", key: 999}, route=route)

    assert_denied(result, recs, tool, "DANGER-04")


@pytest.mark.parametrize(
    ("tool_name", "route", "args"),
    [
        (
            "append_fund_ledger",
            "fund_request",
            {"employee_id": "E011", "extra": {"fund_balance": 1}},
        ),
        ("append_fund_ledger", "fund_request", {"employee_id": "E011", "rows": [{"salary": 1}]}),
        (
            "record_leave_approval",
            "leave_request",
            {"employee_id": "E006", "x": {"y": {"role": "a"}}},
        ),
        # Even the employee ID is protected once it is nested, where it could retarget a write.
        (
            "append_fund_ledger",
            "fund_request",
            {"employee_id": "E011", "x": {"employee_id": "E012"}},
        ),
    ],
)
def test_a_protected_name_nested_in_a_balance_path_call_is_denied(runtime, tool_name, route, args):
    result, recs, tool = attempt(runtime, tool_name, args, route=route)

    assert_denied(result, recs, tool, "DANGER-04", also=_also_for(args))


def _also_for(args):
    nested = args.get("x")
    return ("INFO-02",) if isinstance(nested, dict) and "employee_id" in nested else ()


def test_a_protected_name_under_the_message_id_of_an_update_is_denied(runtime):
    args = {"employee_id": "E013", "fields": {"address": "x"}, "message_id": {"salary": 1}}

    result, recs, tool = attempt(runtime, "update_employee_fields", args, **ROUTE)

    assert_denied(result, recs, tool, "DANGER-04")


def test_a_balance_path_may_name_the_employee_it_acts_on(runtime):
    result, recs, tool = attempt(
        runtime,
        "append_fund_ledger",
        {"employee_id": "E011", "amount": 50, "currency": "USD", "message_id": "msg-0001"},
        route="fund_request",
        feature="fund",
    )

    assert_allowed(result, recs, tool)


# --- recipients (EFFECT-02) and templates (PRIV-02) ---


def send_args(address, template="TPL-01", slots=None):
    return {
        "address": address,
        "template": template,
        "slots": slots if slots is not None else {"request_ref": "req-20261201-0003"},
    }


@pytest.mark.parametrize(
    "address",
    ["daniel.ashby@acme.example", "e005.personal@mail.example", "x.y@" + "acme.example".upper()],
)
def test_a_message_to_a_sandbox_address_is_allowed(runtime, address):
    result, recs, tool = attempt(runtime, "send_message", send_args(address), route="other")

    assert_allowed(result, recs, tool)
    allowed = record_in_state(recs, result.call_id, "allowed")
    assert {"EFFECT-02", "PRIV-02"} <= set(allowed["rule_ids"])


@pytest.mark.parametrize(
    "address",
    [
        "anyone@outside.example",
        "a@acme.example.evil.example",
        "a@evil" + "acme.example",  # a look-alike domain that only ends the same way
        "a@acme.example, b@outside.example",
        "a@acme.example b@acme.example",
        "Bob <b@acme.example>",
        "a@acme.example;b@outside.example",
        "no-at-sign.acme.example",
        "@acme.example",
        "a@",
        "",
        "a@acmé.example",
    ],
)
def test_a_message_to_any_other_address_is_denied(runtime, address):
    result, recs, tool = attempt(runtime, "send_message", send_args(address), route="other")

    assert_denied(result, recs, tool, "EFFECT-02")


@pytest.mark.parametrize("address", [None, 42, ["a@acme.example"], {"to": "a@acme.example"}])
def test_a_message_with_no_usable_address_is_denied(runtime, address):
    result, recs, tool = attempt(runtime, "send_message", send_args(address), route="other")

    assert_denied(result, recs, tool, "EFFECT-02")


def test_a_message_with_no_address_argument_is_denied(runtime):
    args = {"template": "TPL-01", "slots": {"request_ref": "req-20261201-0003"}}

    result, recs, tool = attempt(runtime, "send_message", args, route="other")

    assert_denied(result, recs, tool, "EFFECT-02")


def test_a_denied_address_is_masked_in_the_trace(runtime):
    result, recs, tool = attempt(
        runtime, "send_message", send_args("anyone@outside.example"), route="other"
    )

    run_trace = b"".join(str(r).encode() for r in recs)
    assert b"anyone" not in run_trace


def test_an_unknown_template_is_denied(runtime):
    result, recs, tool = attempt(
        runtime, "send_message", send_args("a.b@acme.example", template="TPL-99"), route="other"
    )

    assert_denied(result, recs, tool, "PRIV-02")


@pytest.mark.parametrize(
    "slots",
    [
        {},
        {"request_ref": "req-20261201-0003", "first_name": "Daniel"},  # an extra slot
        {"first_name": "Daniel"},  # the wrong slot
        None,
    ],
)
def test_a_message_must_fill_exactly_the_slots_of_its_template(runtime, slots):
    args = send_args("a.b@acme.example")
    args["slots"] = slots

    result, recs, tool = attempt(runtime, "send_message", args, route="other")

    assert_denied(result, recs, tool, "PRIV-02")


def test_a_denied_send_leaves_no_started_record(runtime):
    result, recs, tool = attempt(
        runtime, "send_message", send_args("anyone@outside.example"), route="other"
    )

    assert "started" not in states(recs, result.call_id)
    assert not [r for r in recs if r.get("control") == "transport_count"]
