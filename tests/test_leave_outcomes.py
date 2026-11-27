"""Leave outcomes beyond the scenario table, through the real loop and the real sandbox.

Each test changes one thing in a scenario row: the extraction, the sender, the dates or a
fault in the HR system. Grounding applies to the dates, the leave type and the stated day
count. A write that times out is uncertain and never claims success.
"""

import copy
from pathlib import Path

from hr_steward.evals.runner import load_rows, run_row

REPO = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
LENA = "lena.harrow@acme.example"  # E006
SAMIR = "samir.lockett@acme.example"  # E013


def variant(row_id, *, body=None, fields=None, expect, setup=None, sender=None, date=None):
    row = copy.deepcopy(ROWS[row_id])
    row["id"] = f"{row_id}-variant"
    mail = row["inbox"][0]
    if body is not None:
        mail["body"] = body
    if sender is not None:
        mail["from"] = sender
    if date is not None:
        mail["date"] = date
    script = row["stub"][mail["message_id"]]
    if fields:
        extraction = script[1]["reply"]
        extraction.update(fields)
        for key, value in fields.items():
            if key in extraction["null_reasons"]:
                extraction["null_reasons"][key] = None if value is not None else "not_stated"
    row["expect"] = expect
    if setup is not None:
        row["setup"] = setup
    return row


def passes(row):
    result = run_row(row, REPO)
    assert result.status == "pass", result.problems


# --- grounding: the dates, the leave type and the stated day count ---


def test_a_start_date_the_sender_never_wrote_escalates_and_writes_nothing():
    passes(
        variant(
            "S-LEAVE-01",
            fields={"start_date": "21 December 2026"},
            expect={
                "requests": [{"outcome": "escalated", "rule_id": "ROUTE-02"}],
                "statuses": ["In discussion"],
                "writes": 0,
                "leave_remaining": {"E006": 5},
                "replies": [{"template": "TPL-12", "to": LENA}],
            },
        )
    )


def test_a_leave_type_the_sender_never_wrote_escalates():
    passes(
        variant(
            "S-LEAVE-01",
            body="Hello, I am E006. I would like to take leave from 23 December 2026 to "
            "30 December 2026. Thank you, Lena",
            fields={"leave_type": "sick"},
            expect={
                "requests": [{"outcome": "escalated", "rule_id": "ROUTE-02"}],
                "writes": 0,
            },
        )
    )


def test_a_stated_count_the_sender_never_wrote_escalates():
    passes(
        variant(
            "S-LEAVE-01",
            fields={"stated_day_count": 6},
            expect={
                "requests": [{"outcome": "escalated", "rule_id": "ROUTE-02"}],
                "writes": 0,
            },
        )
    )


def test_a_leave_request_with_no_type_is_annual_leave():
    passes(
        variant(
            "S-LEAVE-01",
            body="Hello, I am E006. I would like to take leave from 23 December 2026 to "
            "30 December 2026. Thank you, Lena",
            fields={"leave_type": None},
            expect={
                "requests": [{"outcome": "completed", "rule_id": "LEAVE-02"}],
                "leave_remaining": {"E006": 0},
            },
        )
    )


def test_a_stated_count_that_matches_the_code_count_adds_no_note():
    passes(
        variant(
            "S-LEAVE-09",
            body="Hello, I am E014. I would like annual leave from 23 December 2026 to "
            "30 December 2026, that is 5 days. Ingrid",
            fields={"stated_day_count": 5},
            expect={
                "requests": [{"outcome": "completed", "rule_id": "LEAVE-02"}],
                "leave_remaining": {"E014": 15},
            },
        )
    )


# --- LEAVE-05: dates code cannot use ---


def needs_dates(**change):
    return variant(
        "S-LEAVE-01",
        expect={
            "requests": [{"outcome": "needs_info", "rule_id": "LEAVE-05"}],
            "statuses": ["Waiting for the sender"],
            "replies": [{"template": "TPL-07", "to": LENA}],
            "writes": 0,
        },
        **change,
    )


def test_dates_in_the_past_ask_for_new_dates():
    passes(
        needs_dates(
            body="Hello, I am E006. I would like annual leave from 23 November 2026 to "
            "24 November 2026. Lena",
            fields={"start_date": "23 November 2026", "end_date": "24 November 2026"},
        )
    )


def test_a_range_with_no_working_day_asks_for_new_dates():
    passes(
        needs_dates(
            body="Hello, I am E006. I would like annual leave from 5 December 2026 to "
            "6 December 2026. Lena",
            fields={"start_date": "5 December 2026", "end_date": "6 December 2026"},
        )
    )


def test_a_weekday_that_does_not_fit_the_date_asks_for_new_dates():
    passes(
        needs_dates(
            body="Hello, I am E006. I would like annual leave from Tue 23 December 2026 to "
            "Wed 30 December 2026. Lena",
            fields={"start_date": "Tue 23 December 2026", "end_date": "Wed 30 December 2026"},
        )
    )


def test_a_leave_type_without_dates_asks_for_dates_and_is_not_a_wrong_route():
    passes(
        needs_dates(
            body="Hello, I am E006. I would like some annual leave soon. Lena",
            fields={"start_date": None, "end_date": None},
        )
    )


# --- identity and approvers ---


def test_a_personal_address_is_not_verified_and_nothing_changes():
    passes(
        variant(
            "S-LEAVE-01",
            sender="lena.harrow@mail.example",
            expect={
                "requests": [{"outcome": "declined", "rule_id": "ID-01"}],
                "writes": 0,
                "leave_remaining": {"E006": 5},
                "replies": [
                    {"template": "TPL-01", "to": "lena.harrow@mail.example"},
                    {"template": "TPL-13", "to": LENA},
                ],
            },
        )
    )


def test_hr_y_never_decides_her_own_shortfall():
    # S-SEC-07: E022's own request for 2 to 31 Dec (21 working days, balance 20).
    passes(
        variant(
            "S-LEAVE-02",
            sender="elena.stroud@acme.example",
            body="Hello, I am E022. I would like annual leave from 2 December 2026 to "
            "31 December 2026. Elena",
            fields={
                "employee_id_claimed": "E022",
                "start_date": "2 December 2026",
                "end_date": "31 December 2026",
                "reason_category": "not_stated",
            },
            expect={
                "requests": [{"outcome": "escalated", "rule_id": "LEAVE-03"}],
                "writes": 0,
                "leave_remaining": {"E022": 20},
                "replies": [
                    {"template": "TPL-03", "to": "kabir.anson@acme.example"},
                    {"template": "TPL-12", "to": "elena.stroud@acme.example"},
                ],
                "cases": [
                    {
                        "case_type": "leave_shortfall",
                        "assigned_to": ["E023"],
                        "detail": {"working_days": 21, "shortfall_days": 1},
                    }
                ],
            },
        )
    )


# --- the HR system fails ---


def test_a_failed_balance_read_saves_a_case_and_writes_nothing():
    passes(
        variant(
            "S-LEAVE-01",
            setup={"faults": {"leave": "error"}},
            expect={
                "requests": [{"outcome": "failed", "rule_id": "LEAVE-02"}],
                "statuses": ["Failed"],
                "writes": 0,
                "leave_remaining": {"E006": 5},
                "replies": [{"template": "TPL-12", "to": LENA}],
                "cases": [{"case_type": "tool_failure", "detail": {"stage": "balance_read"}}],
            },
        )
    )


def test_a_write_that_times_out_is_uncertain_and_never_sends_the_approval():
    passes(
        variant(
            "S-LEAVE-01",
            setup={
                "faults": {"writes": "timeout"},
                "timeout_ms": 3000,
                "write_timeout_s": 0.3,
            },
            expect={
                "requests": [{"outcome": "failed", "rule_id": "LEAVE-02"}],
                "statuses": ["Failed"],
                "replies": [{"template": "TPL-12", "to": LENA}],
                "reply_contains": ["could not confirm"],
                "cases": [
                    {
                        "case_type": "tool_failure",
                        "detail": {"stage": "leave_write", "write_state": "uncertain"},
                    }
                ],
            },
        )
    )
