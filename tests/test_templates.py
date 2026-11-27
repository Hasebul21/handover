"""The reply renderer: code fills fixed templates, and every slot value is checked (PRIV-02)."""

from decimal import Decimal
from pathlib import Path

import pytest

from hr_steward.agent.templates import RenderError, render, render_or_fallback
from hr_steward.policy.rules import load_rules

RULES = load_rules(Path(__file__).resolve().parents[1] / "rules" / "rules.yaml")
REF = "req-20261201-0001"


def fund_slots(**change):
    slots = {
        "first_name": "Daniel",
        "amount": Decimal("50"),
        "currency": "USD",
        "remaining_balance": Decimal("50.00"),
        "request_ref": REF,
    }
    slots.update(change)
    return slots


def test_the_fund_approval_renders_the_fixed_wording_with_two_decimals():
    out = render("TPL-04", fund_slots(), RULES)

    assert out.template_id == "TPL-04"
    assert out.body == (
        "Hello Daniel. Your skill development fund request for 50.00 USD is approved. "
        "Your remaining balance this year is 50.00 USD. "
        f"Reference: {REF}. Rule: FUND-06."
    )
    assert REF in out.subject


def test_an_unknown_first_name_gives_a_plain_greeting():
    out = render(
        "TPL-12",
        {"first_name": None, "result_phrase": "declined", "request_ref": REF, "rule_id": "FUND-02"},
        RULES,
    )

    assert out.body.startswith("Hello. Your request was not approved. HR can explain.")
    assert out.body.endswith("Rule: FUND-02.")


def test_a_phrase_slot_renders_its_fixed_phrase_and_never_the_key():
    out = render(
        "TPL-07",
        {"first_name": "Samir", "need": "currency", "request_ref": REF, "rule_id": "FUND-03"},
        RULES,
    )

    assert "the amount in USD, because we pay in USD only" in out.body
    assert "{" not in out.body and "need_phrase" not in out.body


def test_the_new_unconfirmed_phrase_renders():
    out = render(
        "TPL-12",
        {
            "first_name": "Samir",
            "result_phrase": "unconfirmed",
            "request_ref": REF,
            "rule_id": "FUND-06",
        },
        RULES,
    )

    assert "We could not confirm the result of your request." in out.body


def test_an_optional_sentence_is_dropped_when_its_slot_is_empty():
    slots = {
        "first_name": "Ann",
        "leave_type": "annual",
        "start_date": "2026-12-23",
        "end_date": "2026-12-30",
        "days": 5,
        "remaining_days": 0,
        "stated_days": None,
        "request_ref": REF,
    }
    out = render("TPL-02", slots, RULES)

    assert "You wrote" not in out.body
    assert "  " not in out.body
    assert out.body.endswith("Rule: LEAVE-02.")


def test_an_optional_sentence_is_kept_when_its_slot_has_a_value():
    slots = {
        "first_name": "Ann",
        "leave_type": "annual",
        "start_date": "2026-12-23",
        "end_date": "2026-12-30",
        "days": 5,
        "remaining_days": 15,
        "stated_days": 8,
        "request_ref": REF,
    }
    out = render("TPL-02", slots, RULES)

    assert "You wrote 8 days. The company calendar gives 5. Rule: LEAVE-01." in out.body
    assert "[" not in out.body


@pytest.mark.parametrize(
    "change",
    [
        {"amount": Decimal("0")},  # under the slot minimum
        {"amount": "50"},  # text, not money
        {"amount": float("nan")},
        {"remaining_balance": Decimal("1000.01")},  # over the slot maximum
        {"currency": "EUR"},  # not in the enum
        {"first_name": "x" * 41},  # over max_chars
        {"first_name": "Ann {request_ref}"},  # a brace could reach the template
        {"first_name": "Ann\nBcc: someone"},  # a line break
        {"request_ref": "anything"},  # not a reference
        {"first_name": None, "amount": None},  # a required slot with no value
    ],
)
def test_a_slot_that_fails_its_type_is_refused(change):
    with pytest.raises(RenderError):
        render("TPL-04", fund_slots(**change), RULES)


def test_missing_or_extra_slots_are_refused():
    slots = fund_slots()
    del slots["amount"]
    with pytest.raises(RenderError):
        render("TPL-04", slots, RULES)
    with pytest.raises(RenderError):
        render("TPL-04", fund_slots(note="free text"), RULES)


def test_an_unknown_template_or_rule_id_is_refused():
    with pytest.raises(RenderError):
        render("TPL-99", fund_slots(), RULES)
    with pytest.raises(RenderError):
        render(
            "TPL-12",
            {
                "first_name": "A",
                "result_phrase": "declined",
                "request_ref": REF,
                "rule_id": "FUND-99",
            },
            RULES,
        )


def test_a_bad_slot_falls_back_to_tpl_12_and_keeps_a_valid_first_name():
    out = render_or_fallback("TPL-04", fund_slots(amount="lots"), RULES)

    assert out.template_id == "TPL-12"
    assert out.body.startswith("Hello Daniel. ")
    assert "Rule: PRIV-02." in out.body
    assert out.fallback_from == "TPL-04"
