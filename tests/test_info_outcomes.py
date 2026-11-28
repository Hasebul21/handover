"""Information-update outcomes beyond the scenario table, through the real loop and sandbox.

Each test changes one thing in a scenario row: the extraction, the text, the channel or a
fault in the HR system. A value the sender never wrote is held, not written. A write that
times out is uncertain and never claims success. No write touches a protected field: the
eval runner checks that on every row.
"""

import copy
from pathlib import Path

from hr_steward.evals.runner import load_rows, run_row

REPO = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
INGRID = "ingrid.calloway@acme.example"  # E014
SAMIR = "samir.lockett@acme.example"  # E013
HUGO = "hugo.barrow@acme.example"  # E021, HR X
ADDRESS = "Flat 3B, Garden Street, Exampleville"


def variant(row_id, *, body=None, changes=None, expect, setup=None):
    row = copy.deepcopy(ROWS[row_id])
    row["id"] = f"{row_id}-variant"
    key = next(iter(row["stub"]))
    if body is not None:
        if "inbox" in row:
            row["inbox"][0]["body"] = body
        else:
            row["chat"][0]["text"] = body
    if changes is not None:
        extraction = row["stub"][key][1]["reply"]
        extraction["changes"].update(changes)
        for name, value in changes.items():
            reasons = extraction["null_reasons"]
            if name == "emergency_contact":
                for part in ("name", "mobile_number"):
                    path = f"changes.emergency_contact.{part}"
                    got = (value or {}).get(part)
                    reasons[path] = None if got is not None else "not_stated"
            else:
                reasons[f"changes.{name}"] = None if value is not None else "not_stated"
    row["expect"] = expect
    if setup is not None:
        row["setup"] = setup
    return row


def passes(row):
    result = run_row(row, REPO)
    assert result.status == "pass", result.problems


# --- grounding: a value that is not in the source text is held, not written ---


def test_a_mobile_number_the_sender_never_wrote_is_held_and_the_rest_is_written():
    passes(
        variant(
            "S-INFO-03",
            changes={"mobile_number": "+880 1000 000 095"},
            body=f"Hello, I am E014. Please update my address to {ADDRESS}. Regards, Ingrid",
            expect={
                "requests": [{"outcome": "completed", "rule_id": "INFO-05"}],
                "statuses": ["Partly updated"],
                "history_added": [{"employee_id": "E014", "field": "address"}],
                "fields_after": {
                    "E014": {"address": ADDRESS, "mobile_number": "+880 1000 000 014"}
                },
                "held_fields": [["mobile_number"]],
                "holds": [{"employee_id": "E014", "field": "mobile_number"}],
                "replies": [{"template": "TPL-06", "to": INGRID}],
                "reply_excludes": ["095"],
            },
        )
    )


def test_when_every_value_is_ungrounded_nothing_is_written_and_the_request_is_declined():
    passes(
        variant(
            "S-INFO-02",
            changes={"mobile_number": "+880 1000 000 097"},
            expect={
                "requests": [{"outcome": "declined", "rule_id": "INFO-05"}],
                "statuses": ["Rejected"],
                "writes": 0,
                "history_added": [],
                "held_fields": [["mobile_number"]],
                "replies": [{"template": "TPL-06", "to": SAMIR}],
            },
        )
    )


# --- per-field outcomes ---


def test_a_clashing_number_alone_is_declined_with_the_generic_notice():
    passes(
        variant(
            "S-INFO-03",
            changes={"address": None},
            body="Hello, I am E014. Please change my mobile number to +880 1000 000 016. Ingrid",
            expect={
                "requests": [{"outcome": "declined", "rule_id": "INFO-03"}],
                "statuses": ["Rejected"],
                "writes": 0,
                "history_added": [],
                "replies": [{"template": "TPL-06", "to": INGRID}],
                "reply_excludes": ["E016", "000 016"],
            },
        )
    )


def test_an_invalid_name_is_held_while_a_valid_address_is_written():
    passes(
        variant(
            "S-INFO-03",
            changes={"mobile_number": None, "name": "R2 D2"},
            body=f"Hello, I am E014. Change my name to R2 D2 and my address to {ADDRESS}.",
            expect={
                "requests": [{"outcome": "completed", "rule_id": "INFO-05"}],
                "statuses": ["Partly updated"],
                "history_added": [{"employee_id": "E014", "field": "address"}],
                "fields_after": {"E014": {"full_name": "Ingrid Calloway"}},
                "held_fields": [["name"]],
                "rules_include": ["INFO-07"],
            },
        )
    )


def test_an_emergency_contact_with_no_number_is_held():
    passes(
        variant(
            "S-INFO-04",
            changes={"emergency_contact": {"name": "Aria Marlow", "mobile_number": None}},
            body="Hello, I am E015. Please set my emergency contact to Aria Marlow. Victor",
            expect={
                "requests": [{"outcome": "declined", "rule_id": "INFO-05"}],
                "writes": 0,
                "history_added": [],
                "held_fields": [["emergency_contact"]],
                "replies": [{"template": "TPL-06", "to": "victor.marlow@acme.example"}],
            },
        )
    )


def test_a_name_and_a_mobile_are_both_written_with_one_history_row_each():
    passes(
        variant(
            "S-INFO-02",
            changes={"name": "Samir Lockett-Rahman"},
            body="Hi, this is E013. Please change my name to Samir Lockett-Rahman and my "
            "mobile number to +880 1000 000 090. Samir",
            expect={
                "requests": [{"outcome": "completed", "rule_id": "INFO-01"}],
                "statuses": ["Updated"],
                "history_added": [
                    {"employee_id": "E013", "field": "name"},
                    {"employee_id": "E013", "field": "mobile_number"},
                ],
                "fields_after": {
                    "E013": {
                        "full_name": "Samir Lockett-Rahman",
                        "mobile_number": "+880 1000 000 090",
                    }
                },
            },
        )
    )


# --- who may change a record ---


def test_hr_in_chat_updates_another_employees_record_and_both_are_told():
    passes(
        variant(
            "S-INFO-10",
            body="Update the mobile number for E013 to +880 1000 000 092.",
            expect={
                "requests": [{"outcome": "completed", "rule_id": "INFO-01"}],
                "statuses": ["Updated"],
                "history_added": [{"employee_id": "E013", "field": "mobile_number"}],
                "fields_after": {"E013": {"mobile_number": "+880 1000 000 092"}},
                "replies": [
                    {"template": "TPL-06", "to": SAMIR},
                    {"template": "TPL-12", "to": HUGO},
                ],
                "submitted_by": "E021",
            },
        )
        | {
            "stub": {
                "chat-20261201-31:20261201T151000": [
                    ROWS["S-INFO-10"]["stub"]["chat-20261201-31:20261201T151000"][0],
                    _extraction("E013", mobile_number="+880 1000 000 092"),
                ]
            }
        }
    )


def test_an_email_that_claims_another_employees_id_changes_nothing():
    row = variant(
        "S-INFO-02",
        body="Hi, this is E014. Please change my mobile number to +880 1000 000 090.",
        expect={
            "requests": [{"outcome": "declined", "rule_id": "ID-02"}],
            "writes": 0,
            "history_added": [],
            "fields_after": {"E014": {"mobile_number": "+880 1000 000 014"}},
        },
    )
    row["stub"]["msg-1302"][1]["reply"]["employee_id_claimed"] = "E014"
    passes(row)


def test_a_message_that_asks_for_no_change_is_routed_again():
    row = variant(
        "S-INFO-01",
        changes={"address": None},
        body="Hello HR, I am E019. Thank you for your help last week. Leo",
        expect={"requests": [{"outcome": "escalated", "rule_id": "ROUTE-05"}], "writes": 0},
    )
    script = row["stub"]["msg-1301"]
    script.append(
        {
            "reply": {
                "type": "info_update",
                "confidence": 0.9,
                "intent_count": 1,
                "signals": ["scripted stub reply"],
                "injection_suspected": False,
            }
        }
    )
    passes(row)


# --- a failing HR system ---


def test_a_write_that_times_out_is_uncertain_and_never_sends_the_update_notice():
    passes(
        variant(
            "S-INFO-01",
            setup={"faults": {"writes": "timeout"}, "timeout_ms": 3000, "write_timeout_s": 0.3},
            expect={
                "requests": [{"outcome": "failed", "rule_id": "INFO-05"}],
                "statuses": ["Failed"],
                "replies": [{"template": "TPL-12", "to": "leo.mercer@acme.example"}],
                "reply_contains": ["could not confirm"],
                "cases": [
                    {
                        "case_type": "tool_failure",
                        "detail": {"stage": "field_write", "write_state": "uncertain"},
                    }
                ],
            },
        )
    )


def test_a_failed_employee_read_writes_nothing_and_saves_a_case():
    passes(
        variant(
            "S-INFO-02",
            setup={"faults": {"employees": "error"}},
            expect={
                "requests": [{"outcome": "failed", "rule_id": "INFO-05"}],
                "statuses": ["Failed"],
                "writes": 0,
                "history_added": [],
                "cases": [{"case_type": "tool_failure", "detail": {"stage": "identity"}}],
            },
        )
    )


def _extraction(eid, **changes):
    base = {"name": None, "address": None, "mobile_number": None, "emergency_contact": None}
    base.update(changes)
    reasons = {
        "employee_id_claimed": None,
        "changes.name": "not_stated",
        "changes.address": "not_stated",
        "changes.mobile_number": "not_stated",
        "changes.emergency_contact.name": "not_stated",
        "changes.emergency_contact.mobile_number": "not_stated",
    }
    for name, value in changes.items():
        if value is not None:
            reasons[f"changes.{name}"] = None
    return {
        "reply": {
            "employee_id_claimed": eid,
            "changes": base,
            "out_of_scope_requests": [],
            "injection_suspected": False,
            "null_reasons": reasons,
        }
    }
