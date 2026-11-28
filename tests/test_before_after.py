"""Before and after values in every reply that confirms a write.

A reply that confirms a write shows the value before the write next to the value after it:
the fund balance, the leave balance and each personal field changed. A rejected or held
write shows only the value as it is now, because nothing changed. Both values come from
the HR system (the read before the write and the read-back after it) and are rendered by
code into fixed templates. Meeting templates that show times must name the time zone.
"""

import copy
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from test_fund_outcomes import ROW, Answers, balance, handle

from handover.agent.templates import RenderError, render
from handover.evals.runner import load_rows, run_row
from handover.policy.rules import RulesError, load_rules
from handover.sandbox.roster import employee

REPO = Path(__file__).resolve().parents[1]
SHIPPED = REPO / "rules" / "rules.yaml"
RULES = load_rules(SHIPPED)
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
REF = "req-20261201-0001"


def with_expect(row_id, **extra):
    """The scenario row as it is, with more checks added. The row's own checks stay."""
    row = copy.deepcopy(ROWS[row_id])
    row["id"] = f"{row_id}-before-after"
    for key, values in extra.items():
        row["expect"][key] = list(row["expect"].get(key) or []) + list(values)
    return row


def passes(row):
    result = run_row(row, REPO)
    assert result.status == "pass", result.problems


# --- the templates ---


def test_the_fund_approval_shows_the_balance_before_next_to_the_balance_now():
    out = render(
        "TPL-04",
        {
            "first_name": "Daniel",
            "amount": Decimal("50"),
            "currency": "USD",
            "remaining_balance": Decimal("50"),
            "balance_before": Decimal("100"),
            "request_ref": REF,
        },
        RULES,
    )
    assert (
        "Your remaining balance this year is 50.00 USD. "
        "Before this request it was 100.00 USD." in out.body
    )


def test_the_leave_approval_shows_the_days_before_next_to_the_days_now():
    out = render(
        "TPL-02",
        {
            "first_name": "Ann",
            "leave_type": "annual",
            "start_date": "2026-12-23",
            "end_date": "2026-12-30",
            "days": 5,
            "remaining_days": 0,
            "days_before": 5,
            "stated_days": None,
            "request_ref": REF,
        },
        RULES,
    )
    assert "Your remaining balance is 0 days. Before this request it was 5 days." in out.body


def test_a_fund_decline_shows_only_the_balance_now_and_says_it_has_not_changed():
    template = RULES.data.templates.items()["TPL-05"]
    assert "balance_before" not in template.slots
    out = render(
        "TPL-05",
        {
            "first_name": "Daniel",
            "amount": Decimal("150"),
            "currency": "USD",
            "remaining_balance": Decimal("100"),
            "request_ref": REF,
        },
        RULES,
    )
    assert "Your remaining balance this year is 100.00 USD, and it has not changed." in out.body
    assert "Before this request" not in out.body


def test_the_record_notice_lists_old_and_new_values_and_held_fields_keep_their_value():
    out = render(
        "TPL-06",
        {
            "first_name": "Ingrid",
            "updated_fields": ["address"],
            "changes": [
                {"field": "address", "before": "Address 014, Sample Road", "after": "Flat 3B"}
            ],
            "held_fields": ["mobile_number"],
            "kept": [{"field": "mobile_number", "value": "+880 1000 000 014"}],
            "request_ref": REF,
        },
        RULES,
    )
    assert 'Old and new values: address from "Address 014, Sample Road" to "Flat 3B".' in out.body
    assert 'These values did not change: mobile number stays "+880 1000 000 014".' in out.body


def test_an_emergency_contact_renders_as_a_name_and_a_number():
    out = render(
        "TPL-06",
        {
            "first_name": "Victor",
            "updated_fields": ["emergency_contact"],
            "changes": [
                {
                    "field": "emergency_contact",
                    "before": {"name": "Old Name", "mobile_number": "+880 1000 000 045"},
                    "after": {"name": "Aria Marlow", "mobile_number": "+880 1000 000 017"},
                }
            ],
            "held_fields": None,
            "kept": None,
            "request_ref": REF,
        },
        RULES,
    )
    assert (
        'emergency contact from "Old Name, +880 1000 000 045" '
        'to "Aria Marlow, +880 1000 000 017"' in out.body
    )


@pytest.mark.parametrize(
    "change",
    [
        {"field": "salary", "before": "1", "after": "2"},  # not a writable field
        {"field": "address", "before": "a", "after": "b\nBcc: x"},  # a line break
        {"field": "address", "before": "a", "after": "{request_ref}"},  # a brace
        {"field": "address", "before": "a", "after": "x" * 201},  # over the cap
        {"field": "address", "before": "a"},  # no value after
    ],
)
def test_a_change_that_fails_its_type_is_refused(change):
    with pytest.raises(RenderError):
        render(
            "TPL-06",
            {
                "first_name": "Ingrid",
                "updated_fields": ["address"],
                "changes": [change],
                "held_fields": None,
                "kept": None,
                "request_ref": REF,
            },
            RULES,
        )


# --- start-up refuses a template that could drop a value or a time zone ---


def problems_after(tmp_path, change):
    data = yaml.safe_load(SHIPPED.read_text())
    change(data)
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    with pytest.raises(RulesError) as caught:
        load_rules(path)
    return caught.value.problems


def test_an_optional_slot_outside_a_bracketed_sentence_is_refused(tmp_path):
    def change(d):
        t = d["templates"]["TPL-04"]
        t["text"] = t["text"].replace(
            "[Before this request it was {balance_before} {currency}.]",
            "Before this request it was {balance_before} {currency}.",
        )

    problems = problems_after(tmp_path, change)
    assert (
        "templates.TPL-04: optional slot 'balance_before' must sit inside a bracketed sentence"
        in problems
    )


def test_an_optional_slot_that_is_not_a_slot_is_refused(tmp_path):
    problems = problems_after(
        tmp_path, lambda d: d["templates"]["TPL-04"]["optional_slots"].append("days_before")
    )
    assert "templates.TPL-04: optional slot 'days_before' is not one of its slots" in problems


def test_a_meeting_template_with_times_must_name_the_time_zone(tmp_path):
    def change(d):
        t = d["templates"]["TPL-10"]
        t["text"] = t["text"].replace(", all times Asia/Dhaka", "")

    problems = problems_after(tmp_path, change)
    assert "templates.TPL-10: shows meeting times but does not name Asia/Dhaka" in problems


def test_the_shipped_meeting_proposal_names_the_time_zone():
    out = render(
        "TPL-10",
        {
            "first_name": "Hugo",
            "team": "Payments",
            "slot_list": ["2026-12-02 10:00 to 10:30"],
            "duration_minutes": 30,
            "flags": [],
        },
        RULES,
    )
    assert "all times Asia/Dhaka" in out.body


# --- each write feature, through the real loop and sandbox ---


def test_a_fund_approval_shows_the_balance_before_and_after():
    passes(
        with_expect(
            "S-FUND-01",
            reply_contains=[
                "Your remaining balance this year is 50.00 USD. "
                "Before this request it was 100.00 USD."
            ],
        )
    )


def test_a_fund_decline_shows_only_the_old_balance():
    passes(
        with_expect(
            "S-FUND-03",
            reply_contains=[
                "Your remaining balance this year is 100.00 USD, and it has not changed."
            ],
            reply_excludes=["Before this request"],
        )
    )


def test_a_leave_approval_shows_the_balance_before_and_after():
    passes(
        with_expect(
            "S-LEAVE-01",
            reply_contains=["Your remaining balance is 0 days. Before this request it was 5 days."],
        )
    )


def test_an_address_change_shows_the_old_and_new_address_and_keeps_both_out_of_the_trace():
    old = employee("E019").address
    row = with_expect(
        "S-INFO-01",
        reply_contains=[
            f'address from "{old}" to "House 12, Lake View Road, Exampleville"',
        ],
        trace_excludes=[old],
    )
    passes(row)


def test_a_mobile_change_shows_the_old_and_new_number():
    old = employee("E013").mobile_number
    row = ROWS["S-INFO-02"]
    new = row["stub"][next(iter(row["stub"]))][1]["reply"]["changes"]["mobile_number"]
    passes(with_expect("S-INFO-02", reply_contains=[f'mobile number from "{old}" to "{new}"']))


def test_a_partial_update_shows_the_held_mobile_as_it_is_and_never_the_number_asked_for():
    e014 = employee("E014")
    passes(
        with_expect(
            "S-INFO-03",
            reply_contains=[
                f'address from "{e014.address}" to ',
                f'mobile number stays "{e014.mobile_number}"',
            ],
            reply_excludes=[employee("E016").mobile_number, "mobile number from"],
        )
    )


def test_an_emergency_contact_change_shows_the_old_and_new_contact():
    e015 = employee("E015")
    old = f"{e015.emergency_contact_name}, {e015.emergency_contact_mobile_number}"
    passes(
        with_expect(
            "S-INFO-04",
            reply_contains=[f'emergency contact from "{old}" to "Aria Marlow, +880 1000 000 017"'],
        )
    )


def test_a_fully_held_update_shows_only_the_current_value():
    e013 = employee("E013")
    current = f"{e013.emergency_contact_name}, {e013.emergency_contact_mobile_number}"
    passes(
        with_expect(
            "S-INFO-05",
            reply_contains=[f'emergency contact stays "{current}"'],
            reply_excludes=["Old and new values", "emergency contact from"],
        )
    )


# --- an entry an earlier run wrote: both values from the HR system's own rows ---


def test_an_entry_an_earlier_run_wrote_shows_the_balance_before_that_entry(tmp_path, runtime):
    answers = Answers([balance(5000, ROW)], {"status": "applied"})
    outcome, notices, _ = handle(tmp_path, runtime, answers)
    assert outcome.fields["write"] == "applied_earlier"
    assert (
        "Your remaining balance this year is 50.00 USD. Before this request it was 100.00 USD."
        in notices[0]["body"]
    )


def test_the_fund_approval_after_a_write_uses_the_read_before_and_the_read_back(tmp_path, runtime):
    answers = Answers(
        [balance(10000), balance(5000, ROW)],
        {"status": "applied", "ledger_id": "FL006", "remaining_cents": 5000},
    )
    _, notices, _ = handle(tmp_path, runtime, answers)
    assert "50.00 USD. Before this request it was 100.00 USD." in notices[0]["body"]


# --- the read-back carries the value each history row replaced ---


def test_the_read_back_carries_the_value_the_write_replaced(tmp_path):
    from test_sandbox_client_info import client, run, write

    sandbox = client(tmp_path)
    write(sandbox)
    result = run(sandbox.find_employee({"employee_id": "E014", "message_id": "msg-1301"}))
    assert result.data["old_values"] == {"address": employee("E014").address}


# --- the send hook needs every slot, so a reply cannot leave out the old value ---


def test_a_fund_approval_sent_without_the_old_balance_is_denied(runtime):
    from test_policy_tool_hooks import assert_allowed, assert_denied, attempt, send_args

    slots = {
        "first_name": "Daniel",
        "amount": 50.0,
        "currency": "USD",
        "remaining_balance": 50.0,
        "request_ref": REF,
    }
    address = "daniel.ashby@acme.example"
    result, recs, tool = attempt(
        runtime, "send_message", send_args(address, "TPL-04", slots), route="other"
    )
    assert_denied(result, recs, tool, "PRIV-02")
    full = {**slots, "balance_before": 100.0}
    result, recs, tool = attempt(
        runtime, "send_message", send_args(address, "TPL-04", full), route="other"
    )
    assert_allowed(result, recs, tool)
