"""Approval binding: an HR approval covers exactly one action.

Each slot in a meeting proposal is one action: the tool `book_event`, its arguments (the
booking key, the attendees in order, the start and the end), the employee the action is
for and the request that raised it. Its SHA-256 digest is saved in `pending_approvals`
when the proposal is saved and written to the trace. HR's confirm is bound to that digest,
is used once and expires after `meetings.confirmation_expiry_minutes`. Before the booking,
the dates, the team, the leave records and the calendars are read again. The action built
from what was read must give the digest HR approved, or nothing is booked: the request
ends `escalated` with a case for a person. The approver is never the employee the action
is for when someone else raised it, and never the request that made the proposal.
"""

import copy
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from hr_steward.agent.approvals import action_digest, booking_action
from hr_steward.agent.meeting_store import MeetingStore
from hr_steward.evals.runner import load_rows, run_row
from hr_steward.state import AgentState

from support.workspace import REPO

ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
AT = datetime.fromisoformat("2026-12-01T10:00:00+06:00")
SLOTS = [
    {"slot_id": "s1", "start": "2026-12-09T14:30:00+06:00", "end": "2026-12-09T15:30:00+06:00"},
    {"slot_id": "s2", "start": "2026-12-16T14:30:00+06:00", "end": "2026-12-16T15:30:00+06:00"},
]
MEMBERS = ["E011", "E012", "E013", "E014", "E015"]


# --- the digest ---


def test_the_digest_is_the_sha256_of_tool_arguments_employee_and_request():
    digest = action_digest(
        tool="book_event",
        arguments={"start_at": "a", "members": ["E011"]},
        employee_id="E021",
        request_id="req-1",
    )
    assert len(digest) == 64 and int(digest, 16) >= 0
    same = action_digest(
        tool="book_event",
        arguments={"members": ["E011"], "start_at": "a"},
        employee_id="E021",
        request_id="req-1",
    )
    assert same == digest  # key order in the arguments does not matter


@pytest.mark.parametrize(
    "change",
    [
        {"tool": "cancel_event"},
        {"arguments": {"start_at": "b", "members": ["E011"]}},
        {"arguments": {"start_at": "a", "members": ["E011", "E012"]}},
        {"employee_id": "E022"},
        {"request_id": "req-2"},
    ],
)
def test_any_change_to_the_action_changes_the_digest(change):
    base = {
        "tool": "book_event",
        "arguments": {"start_at": "a", "members": ["E011"]},
        "employee_id": "E021",
        "request_id": "req-1",
    }
    assert action_digest(**{**base, **change}) != action_digest(**base)


def test_a_booking_action_names_the_key_the_attendees_in_order_and_the_times():
    tool, arguments = booking_action("prop-1", SLOTS[0], ["E013", "E011"])
    assert tool == "book_event"
    assert arguments == {
        "booking_key": "prop-1:s1",
        "members": ["E013", "E011"],
        "start_at": SLOTS[0]["start"],
        "end_at": SLOTS[0]["end"],
    }


# --- the store ---


@pytest.fixture
def store(tmp_path):
    state = AgentState.create(tmp_path / "agent_state.db")
    yield MeetingStore(state)
    state.close()


def save(store, *, flags=(), on_behalf_of=None, proposal_id="prop-1", request_id="req-p"):
    extra = {"on_behalf_of": on_behalf_of} if on_behalf_of else {}
    store.save_proposal(
        proposal_id=proposal_id,
        request_id=request_id,
        run_id="run-1",
        session_id="chat-1",
        hr_user="E021",
        team_id="T3",
        team_name="Payments",
        window_start="2026-12-07",
        window_end="2026-12-18",
        duration_minutes=60,
        members=MEMBERS,
        slots=SLOTS,
        flags=list(flags),
        status="waiting",
        created_at=AT,
        expires_at=AT + timedelta(minutes=60),
        **extra,
    )


def claim(store, *, hr_user="E021", request_id="req-b", at=AT + timedelta(minutes=5), slot="s1"):
    return store.claim_approval(
        "prop-1", slot, hr_user=hr_user, session_id="chat-1", at=at, request_id=request_id
    )


def expected(slot, attendees=MEMBERS, employee="E021", request="req-p"):
    tool, arguments = booking_action("prop-1", slot, attendees)
    return action_digest(tool=tool, arguments=arguments, employee_id=employee, request_id=request)


def test_each_slot_digest_and_who_it_is_for_are_saved_with_the_approval(store):
    save(store)
    approval = store.approval("prop-1")
    assert approval["on_behalf_of"] == "E021"  # the HR user who asked, by default
    assert approval["action_digests"] == {"s1": expected(SLOTS[0]), "s2": expected(SLOTS[1])}
    assert approval["approved_digest"] is None


def test_flagged_members_are_not_in_the_approved_action(store):
    save(store, flags=[{"employee_id": "E015", "kind": "no_calendar"}])
    digests = store.approval("prop-1")["action_digests"]
    assert digests["s1"] == expected(SLOTS[0], attendees=MEMBERS[:4])


def test_a_claim_records_the_digest_it_approved(store):
    save(store)
    result = claim(store)
    assert result.kind == "ok"
    assert result.digest == expected(SLOTS[0])
    assert store.approval("prop-1")["approved_digest"] == expected(SLOTS[0])


def test_an_approval_for_a_changed_action_is_refused(store, tmp_path):
    save(store)
    conn = sqlite3.connect(tmp_path / "agent_state.db")
    with conn:
        payload = json.loads(conn.execute("SELECT payload FROM pending_approvals").fetchone()[0])
        payload["slots"][0]["start"] = "2026-12-09T13:30:00+06:00"
        conn.execute("UPDATE pending_approvals SET payload = ?", (json.dumps(payload),))
    conn.close()
    result = claim(store)
    assert result.kind == "changed"
    assert store.approval("prop-1")["status"] == "declined"
    assert store.proposal("prop-1")["status"] == "declined"


def test_an_approval_used_twice_is_refused_the_second_time(store):
    save(store)
    assert claim(store, request_id="req-b").kind == "ok"
    assert claim(store, request_id="req-c").kind == "not_pending"


def test_the_same_request_resumed_gets_its_own_claim_back(store):
    save(store)
    assert claim(store, request_id="req-b").kind == "ok"
    again = claim(store, request_id="req-b")
    assert again.kind == "ok" and again.digest == expected(SLOTS[0])


def test_an_expired_approval_is_refused(store):
    save(store)
    assert claim(store, at=AT + timedelta(minutes=60)).kind == "expired"
    assert store.approval("prop-1")["status"] == "expired"


def test_a_self_approval_is_refused(store):
    # E021 raised the proposal for E022; E022 may not approve an action for themselves.
    save(store, on_behalf_of="E022")
    result = claim(store, hr_user="E022")
    assert result.kind == "self_approval"
    assert store.approval("prop-1")["status"] == "pending"  # the asker may still confirm


def test_the_request_that_made_the_proposal_cannot_approve_it(store):
    save(store)
    assert claim(store, request_id="req-p").kind == "self_approval"


def test_an_older_state_file_gets_the_binding_columns(tmp_path):
    path = tmp_path / "agent_state.db"
    AgentState.create(path).close()
    conn = sqlite3.connect(path)
    with conn:
        conn.execute("DROP TABLE pending_approvals")
        conn.execute(
            "CREATE TABLE pending_approvals (approval_id TEXT PRIMARY KEY, request_id TEXT NOT "
            "NULL, kind TEXT NOT NULL, requested_by TEXT NOT NULL, session_id TEXT NOT NULL, "
            "payload TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, "
            "expires_at TEXT NOT NULL, decided_at TEXT, decided_by_request TEXT)"
        )
    conn.close()
    state = AgentState.create(path)
    store = MeetingStore(state)
    save(store)
    assert store.approval("prop-1")["action_digests"]["s1"] == expected(SLOTS[0])
    state.close()


# --- through the real loop ---


def traces(root: Path) -> list[dict]:
    out = []
    for path in sorted((root / "traces").glob("run-*.jsonl")):
        out += [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return out


def controls(root: Path, name: str) -> list[dict]:
    return [r for r in traces(root) if r.get("control") == name]


def test_the_digests_are_in_the_trace_and_the_booking_matches_the_approved_one(tmp_path):
    result = run_row(copy.deepcopy(ROWS["S-MEET-08"]), REPO, workspace=tmp_path)
    assert result.status == "pass", result.problems
    proposed = controls(tmp_path, "meeting_proposed")[0]
    digest = proposed["slots"][0]["action_digest"]
    assert len(digest) == 64
    checked = [c for c in controls(tmp_path, "approval_checked") if c["result"] == "ok"]
    assert checked[0]["action_digest"] == digest
    bound = controls(tmp_path, "approval_bound")
    assert bound == [
        {**bound[0], "approved_digest": digest, "action_digest": digest, "match": True}
    ]
    state = sqlite3.connect(tmp_path / "data" / "agent_state.db")
    row = state.execute("SELECT action_digests, approved_digest FROM pending_approvals").fetchone()
    state.close()
    assert json.loads(row[0])["s1"] == digest and row[1] == digest


def booking_row(change_setup=None, change_confirm=None, expect=None) -> dict:
    """S-MEET-09 (a saved proposal, then HR's confirm) with no calendar change."""
    row = copy.deepcopy(ROWS["S-MEET-09"])
    row["id"] = "S-MEET-09-binding"
    row["setup"].pop("calendar_busy")
    row["setup"]["meeting_proposals"][0].update(change_setup or {})
    row["chat"][0].update(change_confirm or {})
    row["expect"] = expect
    return row


REFUSED = {
    "requests": [{"outcome": "escalated", "rule_id": "MEET-07"}],
    "cases": [{"case_type": "approval_refused", "assigned_to": ["E022"], "status": "open"}],
    "meeting_events": [],
    "tool_calls": {"book_event": 0},
    "writes": 0,
}


def test_a_team_that_changed_since_the_proposal_refuses_the_approval_with_a_case(tmp_path):
    # E009 was in the proposal but is not in the Payments team now: the action HR approved
    # had E009 in it, the booking would not, so nothing is booked.
    expect = {
        **REFUSED,
        "cases": [{**REFUSED["cases"][0], "detail": {"reason": "action_changed"}}],
        "meeting_proposals": [{"team_id": "T3", "status": "declined"}],
    }
    row = booking_row({"members": ["E009", *MEMBERS]}, expect=expect)
    result = run_row(row, REPO, workspace=tmp_path)
    assert result.status == "pass", result.problems
    bound = controls(tmp_path, "approval_bound")
    assert len(bound) == 1 and bound[0]["match"] is False
    assert bound[0]["approved_digest"] != bound[0]["action_digest"]


def test_a_slot_that_has_already_started_refuses_the_approval_with_a_case(tmp_path):
    slots = [
        {"slot_id": "s1", "start": "2026-12-01T10:05:00+06:00", "end": "2026-12-01T11:05:00+06:00"}
    ]
    expect = {
        **REFUSED,
        "cases": [{**REFUSED["cases"][0], "detail": {"reason": "dates_changed"}}],
        "meeting_proposals": [{"team_id": "T3", "status": "declined"}],
        "tool_calls": {"book_event": 0, "read_calendar": 0},
    }
    row = booking_row(
        {"window_start": "2026-12-01", "slots": slots},
        {"timestamp": "2026-12-01T10:12:00+06:00"},
        expect,
    )
    result = run_row(row, REPO, workspace=tmp_path)
    assert result.status == "pass", result.problems


def test_a_self_approval_through_the_chat_is_refused_with_a_case(tmp_path):
    # E021 asked for the meeting on E023's behalf; E023 confirms it in the same session.
    expect = {
        **REFUSED,
        "cases": [
            {
                "case_type": "approval_refused",
                "assigned_to": ["E022"],
                "detail": {"reason": "self_approval"},
            }
        ],
        "meeting_proposals": [{"team_id": "T3", "status": "waiting"}],
        "tool_calls": {"book_event": 0, "read_calendar": 0},
    }
    row = booking_row({"on_behalf_of": "E023"}, {"hr_user": "E023"}, expect)
    result = run_row(row, REPO, workspace=tmp_path)
    assert result.status == "pass", result.problems
