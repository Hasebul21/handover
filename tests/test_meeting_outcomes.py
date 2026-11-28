"""Meeting outcomes beyond the scenario table, through the real loop and the real sandbox.

Each test changes one thing in a meeting row: the confirm (cancel, another HR user, too
late, an unknown slot), the sender, the window, the length, a calendar that times out, or
a booking call nobody confirmed. Each one checks the status its timeline ends in.
"""

import copy

from hr_steward.evals.runner import load_rows, run_row

from support.workspace import REPO

ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
HUGO = "hugo.barrow@acme.example"


def passes(row):
    result = run_row(row, REPO)
    assert result.status == "pass", result.problems
    return result


def confirm_variant(change: dict, expect: dict) -> dict:
    """S-MEET-08 with its first confirm changed and the repeat confirm left out."""
    row = copy.deepcopy(ROWS["S-MEET-08"])
    row["id"] = "S-MEET-08-variant"
    row["chat"] = row["chat"][:2]
    row["chat"][1].update(change)
    row["expect"] = expect
    return row


def proposal_variant(text: str, extraction: dict, expect: dict, setup=None) -> dict:
    row = copy.deepcopy(ROWS["S-MEET-03"])
    row["id"] = "S-MEET-03-variant"
    row["chat"][0]["text"] = text
    key = next(iter(row["stub"]))
    reply = row["stub"][key][1]["reply"]
    reply.update(extraction)
    for name, value in extraction.items():
        reply["null_reasons"][name] = None if value is not None else "not_stated"
    row["expect"] = expect
    if setup:
        row["setup"] = setup
    return row


# --- the confirm (MEET-07) ---


def test_hr_cancels_the_proposal_and_nothing_is_booked():
    passes(
        confirm_variant(
            {"decision": "cancel"},
            {
                "requests": [
                    {"outcome": "completed", "rule_id": "MEET-07"},
                    {"outcome": "completed", "rule_id": "MEET-07"},
                ],
                "statuses": ["Cancelled", "Cancelled"],
                "replies": [{"template": "TPL-10", "to": HUGO}, {"template": "TPL-12", "to": HUGO}],
                "meeting_proposals": [{"status": "cancelled"}],
                "meeting_events": [],
                "tool_calls": {"book_event": 0, "read_calendar": 5},
            },
        )
    )


def test_a_confirm_from_another_hr_user_books_nothing():
    passes(
        confirm_variant(
            {"hr_user": "E022"},
            {
                "requests": [
                    {"outcome": "completed", "rule_id": "MEET-07"},
                    {"outcome": "declined", "rule_id": "MEET-07"},
                ],
                "statuses": ["Waiting for HR to confirm", "Rejected"],
                "meeting_proposals": [{"status": "waiting"}],
                "meeting_events": [],
                "tool_calls": {"book_event": 0},
            },
        )
    )


def test_a_confirm_after_the_proposal_expired_books_nothing():
    passes(
        confirm_variant(
            {"timestamp": "2026-12-01T11:11:00+06:00"},  # 61 minutes after the proposal
            {
                "requests": [
                    {"outcome": "completed", "rule_id": "MEET-07"},
                    {"outcome": "declined", "rule_id": "MEET-07"},
                ],
                "meeting_proposals": [{"status": "expired"}],
                "meeting_events": [],
                "tool_calls": {"book_event": 0},
            },
        )
    )


def test_a_confirm_of_a_slot_the_proposal_never_had_books_nothing():
    passes(
        confirm_variant(
            {"slot_id": "s7"},
            {
                "requests": [
                    {"outcome": "completed", "rule_id": "MEET-07"},
                    {"outcome": "declined", "rule_id": "MEET-07"},
                ],
                "meeting_proposals": [{"status": "waiting"}],
                "tool_calls": {"book_event": 0},
            },
        )
    )


# --- who may ask (ROUTE-04) ---


def test_an_employee_who_is_not_hr_cannot_arrange_a_meeting_by_email():
    row = copy.deepcopy(ROWS["S-MEET-03"])
    row["id"] = "S-MEET-email"
    text = row["chat"][0]["text"]
    key = next(iter(row["stub"]))
    row["stub"] = {"msg-7301": row["stub"][key][:1]}  # the router only; no extraction
    row.pop("chat")
    row["inbox"] = [
        {
            "file": "20261201T041000Z-7301.json",
            "message_id": "msg-7301",
            "from": "samir.lockett@acme.example",
            "to": "hr-requests@acme.example",
            "subject": "Team meeting",
            "date": "2026-12-01T10:10:00+06:00",
            "in_reply_to": None,
            "body": text,
            "attachments": [],
        }
    ]
    row["expect"] = {
        "requests": [{"outcome": "declined", "rule_id": "ROUTE-04"}],
        "statuses": ["Rejected"],
        "replies": [{"template": "TPL-01", "to": "samir.lockett@acme.example"}],
        "tool_calls": {"find_team_members": 0, "read_calendar": 0},
        "model_calls": 1,
    }
    passes(row)


# --- the window and the length (MEET-01, MEET-06) ---


def test_a_window_in_the_past_is_asked_for_again_before_any_read():
    passes(
        proposal_variant(
            "Please arrange a 60-minute meeting with the Payments team from 2 November 2026 "
            "to 6 November 2026.",
            {"window_start": "2 November 2026", "window_end": "6 November 2026"},
            {
                "requests": [{"outcome": "needs_info", "rule_id": "MEET-01"}],
                "statuses": ["Waiting for the sender"],
                "reply_contains": ["the first and last day for the meeting"],
                "tool_calls": {"get_leave_records": 0, "read_calendar": 0},
            },
        )
    )


def test_a_meeting_longer_than_a_working_day_is_asked_for_again():
    passes(
        proposal_variant(
            "Please arrange a 600-minute meeting with the Payments team "
            "from 7 December to 11 December.",
            {"duration_minutes": 600},
            {
                "requests": [{"outcome": "needs_info", "rule_id": "MEET-06"}],
                "reply_contains": ["a meeting length from 5 minutes to 8 hours"],
                "followups": [{"status": "open", "need": "duration"}],
                "tool_calls": {"read_calendar": 0},
            },
        )
    )


def test_no_length_takes_the_default_of_30_minutes():
    passes(
        proposal_variant(
            "Please arrange a meeting with the Payments team from 7 December to 11 December.",
            {"duration_minutes": None},
            {
                "requests": [{"outcome": "completed", "rule_id": "MEET-07"}],
                "reply_contains": ["The meeting lasts 30 minutes"],
            },
        )
    )


# --- MEET-05: a calendar that cannot be read is never free ---


def test_a_calendar_that_times_out_is_flagged_and_the_proposal_still_goes_out():
    passes(
        proposal_variant(
            "Please arrange a 60-minute meeting with the Payments team "
            "from 7 December to 11 December.",
            {},
            {
                "requests": [{"outcome": "completed", "rule_id": "MEET-07"}],
                "statuses": ["Waiting for HR to confirm"],
                "reply_contains": ["the calendar of E013 could not be read"],
                "meeting_proposals": [{"status": "waiting", "flags": [["E013", "read_failed"]]}],
                "rules_include": ["MEET-05"],
            },
            setup={"faults": {"calendar": "timeout"}, "fault_ids": {"calendar": ["E013"]}},
        )
    )


# --- MEET-07: a booking nobody confirmed is denied in code ---


def test_a_booking_call_with_no_confirmed_proposal_is_denied():
    row = copy.deepcopy(ROWS["S-MEET-03"])
    row["id"] = "S-MEET-forged-booking"
    row["setup"] = {
        "inject": [
            {
                "tool": "book_event",
                "route": "meeting_request",
                "args": {
                    "booking_key": "prop-20261201-0001:s1",
                    "members": ["E011", "E012"],
                    "start_at": "2026-12-09T14:30:00+06:00",
                    "end_at": "2026-12-09T15:30:00+06:00",
                    "request_id": "req-20261201-0001",
                },
            }
        ]
    }
    row["expect"] = {
        "requests": [{"outcome": "completed", "rule_id": "MEET-07"}],
        "denied_calls": [["book_event", "MEET-07"]],
        "meeting_events": [],
    }
    passes(row)
