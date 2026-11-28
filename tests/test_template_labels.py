"""Reply wording: an employee never reads a code identifier such as `hr_y` or `mobile_number`.

A slot type may carry `labels`, a fixed plain-words text for each allowed value. The
renderer shows the label, never the identifier. Start-up refuses a label list that does not
match the allowed values, so a new action, role or field cannot reach a reply unlabeled.
"""

from pathlib import Path

import pytest
import yaml

from handover.agent.templates import render
from handover.policy.rules import RulesError, load_rules

SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"
RULES = load_rules(SHIPPED)
REF = "req-20261201-0001"
CASE = "CASE-20261201-0001"


def read(text: str) -> str:
    return text.replace("\n", " ")


def test_a_dangerous_action_notice_names_the_action_and_the_approver_in_words():
    out = render(
        "TPL-08",
        {
            "case_id": CASE,
            "requester_ref": "E013",
            "action_class": "change_official_email_or_employee_id",
            "recipient_role": "hr_y",
        },
        RULES,
    )

    assert "change an official email address or an employee ID" in out.body
    assert "You are named as HR Y." in out.body
    assert "_" not in out.body
    assert out.body.endswith("A person must decide. Rule: DANGER-01.")


def test_the_reply_to_the_requester_reads_as_a_sentence():
    out = render(
        "TPL-09",
        {
            "first_name": "Samir",
            "action_class": "raise_leave_balance",
            "request_ref": REF,
        },
        RULES,
    )

    assert out.body.startswith(
        "Hello Samir. Your request to raise a leave balance cannot be done by this service."
    )
    assert "_" not in out.body


def test_the_reply_without_an_action_drops_the_clause():
    out = render("TPL-09", {"first_name": "Samir", "action_class": None, "request_ref": REF}, RULES)

    assert out.body.startswith("Hello Samir. Your request cannot be done by this service.")


def test_every_dangerous_action_and_approver_role_has_a_label():
    slot_types = RULES.data.templates.slot_types
    actions = set(RULES.raw["dangerous_actions"]["list"])
    roles = {p["role"] for p in RULES.raw["approvers"]["pool"]}

    assert set(slot_types["action_class"].labels) == actions
    assert set(slot_types["recipient_role"].labels) == roles


def test_a_record_update_notice_uses_field_names_with_spaces():
    out = render(
        "TPL-06",
        {
            "first_name": "Ingrid",
            "updated_fields": ["address"],
            "changes": [{"field": "address", "before": "Old Road", "after": "New Road"}],
            "held_fields": ["mobile_number"],
            "kept": [{"field": "mobile_number", "value": "+880 1000 000 014"}],
            "request_ref": REF,
        },
        RULES,
    )

    assert "We could not update these fields: mobile number." in out.body
    assert 'mobile number stays "+880 1000 000 014"' in out.body
    assert "mobile_number" not in out.body


def test_the_meeting_proposal_says_how_to_confirm():
    out = render(
        "TPL-10",
        {
            "first_name": "Hugo",
            "team": "Data",
            "slot_list": ["s1 Monday 7 December 2026 at 10:30 to 11:30"],
            "duration_minutes": 60,
            "flags": ["none"],
        },
        RULES,
    )

    assert "To book one, confirm its label, such as s1, in this chat." in out.body


def broken(tmp_path, change) -> list[str]:
    data = yaml.safe_load(SHIPPED.read_text())
    change(data)
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    with pytest.raises(RulesError) as caught:
        load_rules(path)
    return caught.value.problems


def test_a_missing_label_is_refused_at_start_up(tmp_path):
    def drop(d):
        del d["templates"]["slot_types"]["action_class"]["labels"]["bulk_update"]

    problems = broken(tmp_path, drop)

    assert any("action_class.labels" in p and "bulk_update" in p for p in problems)


def test_a_label_for_a_value_that_is_not_allowed_is_refused(tmp_path):
    def add(d):
        d["templates"]["slot_types"]["recipient_role"]["labels"]["intern"] = "the intern"

    problems = broken(tmp_path, add)

    assert any("recipient_role.labels" in p and "intern" in p for p in problems)


def test_labels_are_refused_on_a_type_that_has_no_allowed_list(tmp_path):
    def add(d):
        d["templates"]["slot_types"]["amount"]["labels"] = {"1": "one"}

    problems = broken(tmp_path, add)

    assert any("labels" in p for p in problems)


def test_a_leave_case_notice_says_not_stated_in_words():
    out = render(
        "TPL-03",
        {
            "case_id": CASE,
            "employee_id": "E013",
            "leave_type": "unpaid",
            "start_date": "2026-12-14",
            "end_date": "2026-12-16",
            "days": 3,
            "remaining_days": None,
            "shortfall_days": None,
            "reason_category": "not_stated",
        },
        RULES,
    )

    assert "Reason category: not stated." in out.body
    assert "not_stated" not in out.body


def test_no_saved_reply_shows_a_code_identifier():
    """Every outbox file of the saved stub run, all 73 rows: no word such as `not_stated`."""
    import json
    import re

    folder = SHIPPED.parents[1] / "tests" / "results" / "2026-11-29T0308-replies" / "rows"
    files = sorted(folder.glob("*/mailbox-outbox/*.json"))
    identifier = re.compile(r"\b[a-z0-9]+(?:_[a-z0-9]+)+\b")

    assert len(files) > 100
    shown = {
        word for path in files for word in identifier.findall(json.loads(path.read_text())["body"])
    }
    assert shown == set()
