"""The meeting tables in the agent database (decision 31, MEET-07) and chat follow-ups.

- `meeting_proposals`: what the Meetings page shows: slots, flags and a status.
- `pending_approvals`: the proposal waits here for HR's confirm in the chat. A confirm is
  bound to the proposal, the slot, the session and the HR user who asked. It is used once
  and expires.
- `meeting_events`: a booked meeting with its attendees, slot and request ID.
- `chat_followups`: a needs_info request kept per chat session, so HR's next message in
  that session is merged into it. It expires after a fixed time.
"""

import sqlite3
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from hr_steward.agent.meeting_store import MeetingStore
from hr_steward.state import AgentState

DHAKA = ZoneInfo("Asia/Dhaka")
T0 = datetime(2026, 12, 1, 14, 0, tzinfo=DHAKA)
SLOTS = [
    {"slot_id": "s1", "start": "2026-12-09T14:30:00+06:00", "end": "2026-12-09T15:30:00+06:00"},
    {"slot_id": "s2", "start": "2026-12-16T14:30:00+06:00", "end": "2026-12-16T15:30:00+06:00"},
]


@pytest.fixture
def store(tmp_path):
    with AgentState.create(tmp_path / "agent_state.db") as state:
        yield MeetingStore(state)


def propose(store, *, proposal_id="prop-20261201-0001", request_id="req-20261201-0001", **kw):
    fields = {
        "proposal_id": proposal_id,
        "request_id": request_id,
        "run_id": "run-20261201-0001",
        "session_id": "chat-20261201-m1",
        "hr_user": "E021",
        "team_id": "T3",
        "team_name": "Payments",
        "window_start": "2026-12-07",
        "window_end": "2026-12-11",
        "duration_minutes": 60,
        "members": ["E011", "E012", "E013", "E014", "E015"],
        "slots": SLOTS,
        "flags": [],
        "status": "waiting",
        "created_at": T0,
        "expires_at": T0 + timedelta(minutes=60),
    }
    fields.update(kw)
    store.save_proposal(**fields)
    return fields


# --- proposals and the approval gate (MEET-07) ---


def test_a_waiting_proposal_is_saved_with_its_slots_flags_and_a_pending_approval(store):
    propose(store, flags=[{"employee_id": "E010", "kind": "no_calendar"}])
    row = store.proposal("prop-20261201-0001")
    assert row["status"] == "waiting"
    assert row["slots"] == SLOTS
    assert row["flags"] == [{"employee_id": "E010", "kind": "no_calendar"}]
    assert row["members"] == ["E011", "E012", "E013", "E014", "E015"]
    assert store.approval("prop-20261201-0001")["status"] == "pending"


def test_a_no_slot_proposal_keeps_its_case_and_waits_for_no_approval(store):
    propose(store, slots=[], status="no_slot", case_id="CASE-20261201-0001")
    assert store.proposal("prop-20261201-0001")["case_id"] == "CASE-20261201-0001"
    assert store.approval("prop-20261201-0001") is None


def test_saving_the_same_proposal_again_keeps_one_row(store):
    propose(store)
    propose(store)  # a resumed request writes it again
    assert len(store.proposals()) == 1


def test_a_confirm_claims_the_approval_once(store):
    propose(store)
    first = store.claim_approval(
        "prop-20261201-0001", "s1", hr_user="E021", session_id="chat-20261201-m1",
        at=T0 + timedelta(minutes=1), request_id="req-20261201-0002",
    )  # fmt: skip
    assert first.kind == "ok"
    assert first.slot == SLOTS[0]
    again = store.claim_approval(
        "prop-20261201-0001", "s1", hr_user="E021", session_id="chat-20261201-m1",
        at=T0 + timedelta(minutes=2), request_id="req-20261201-0003",
    )  # fmt: skip
    assert again.kind == "not_pending"


def test_the_request_that_claimed_an_approval_gets_it_again_after_a_crash(store):
    propose(store)
    args = {"hr_user": "E021", "session_id": "chat-20261201-m1", "request_id": "req-20261201-0002"}
    assert store.claim_approval("prop-20261201-0001", "s1", at=T0, **args).kind == "ok"
    assert store.claim_approval("prop-20261201-0001", "s1", at=T0, **args).kind == "ok"


@pytest.mark.parametrize(
    "proposal_id,slot_id,hr_user,session_id,minutes,kind",
    [
        ("prop-20261201-0009", "s1", "E021", "chat-20261201-m1", 1, "unknown"),
        ("prop-20261201-0001", "s7", "E021", "chat-20261201-m1", 1, "unknown_slot"),
        ("prop-20261201-0001", "s1", "E022", "chat-20261201-m1", 1, "not_bound"),
        ("prop-20261201-0001", "s1", "E021", "chat-20261201-zz", 1, "not_bound"),
        ("prop-20261201-0001", "s1", "E021", "chat-20261201-m1", 61, "expired"),
    ],
)
def test_a_confirm_that_does_not_match_the_proposal_is_refused(
    store, proposal_id, slot_id, hr_user, session_id, minutes, kind
):
    propose(store)
    claim = store.claim_approval(
        proposal_id, slot_id, hr_user=hr_user, session_id=session_id,
        at=T0 + timedelta(minutes=minutes), request_id="req-20261201-0002",
    )  # fmt: skip
    assert claim.kind == kind
    if kind == "expired":
        assert store.approval("prop-20261201-0001")["status"] == "expired"
        assert store.proposal("prop-20261201-0001")["status"] == "expired"
    elif kind != "unknown":
        assert store.approval("prop-20261201-0001")["status"] == "pending"


def test_finishing_a_proposal_sets_both_statuses(store):
    propose(store)
    store.finish("prop-20261201-0001", "booked", at=T0)
    assert store.proposal("prop-20261201-0001")["status"] == "booked"
    assert store.approval("prop-20261201-0001")["status"] == "confirmed"
    propose(store, proposal_id="prop-20261201-0002", request_id="req-20261201-0002")
    store.finish("prop-20261201-0002", "declined", at=T0)
    assert store.approval("prop-20261201-0002")["status"] == "declined"


def test_a_booked_event_is_kept_with_attendees_slot_and_request(store):
    propose(store)
    store.save_event(
        event_id="ev-0001",
        proposal_id="prop-20261201-0001",
        request_id="req-20261201-0002",
        team_id="T3",
        start="2026-12-09T14:30:00+06:00",
        end="2026-12-09T15:30:00+06:00",
        attendees=["E011", "E012"],
        status="booked",
        created_at=T0,
    )
    store.save_event(  # a resumed booking request writes the same event again
        event_id="ev-0001",
        proposal_id="prop-20261201-0001",
        request_id="req-20261201-0002",
        team_id="T3",
        start="2026-12-09T14:30:00+06:00",
        end="2026-12-09T15:30:00+06:00",
        attendees=["E011", "E012"],
        status="booked",
        created_at=T0,
    )
    events = store.events()
    assert len(events) == 1
    assert events[0]["attendees"] == ["E011", "E012"]
    assert events[0]["request_id"] == "req-20261201-0002"


# --- chat follow-ups ---


def test_a_follow_up_is_kept_per_session_and_found_before_it_expires(store):
    store.save_followup(
        session_id="chat-20261201-m5", hr_user="E021", request_id="req-20261201-0001",
        route="meeting_request", fields={"team_name": "Payments"}, need="window",
        created_at=T0, expires_at=T0 + timedelta(minutes=30),
    )  # fmt: skip
    found = store.open_followup("chat-20261201-m5", "E021", at=T0 + timedelta(minutes=29))
    assert found["fields"] == {"team_name": "Payments"}
    assert found["need"] == "window"
    assert found["request_id"] == "req-20261201-0001"


def test_a_follow_up_is_not_found_from_another_session_or_another_hr_user(store):
    store.save_followup(
        session_id="chat-20261201-m5", hr_user="E021", request_id="req-20261201-0001",
        route="meeting_request", fields={}, need="window",
        created_at=T0, expires_at=T0 + timedelta(minutes=30),
    )  # fmt: skip
    assert store.open_followup("chat-20261201-m6", "E021", at=T0) is None
    assert store.open_followup("chat-20261201-m5", "E022", at=T0) is None


def test_an_expired_follow_up_is_marked_and_not_merged(store):
    store.save_followup(
        session_id="chat-20261201-m5", hr_user="E021", request_id="req-20261201-0001",
        route="meeting_request", fields={}, need="window",
        created_at=T0, expires_at=T0 + timedelta(minutes=30),
    )  # fmt: skip
    assert store.open_followup("chat-20261201-m5", "E021", at=T0 + timedelta(minutes=31)) is None
    assert store.followups()[0]["status"] == "expired"


def test_a_new_follow_up_replaces_the_open_one_of_the_session(store):
    for n in (1, 2):
        store.save_followup(
            session_id="chat-20261201-m5", hr_user="E021", request_id=f"req-20261201-000{n}",
            route="meeting_request", fields={"n": n}, need="window",
            created_at=T0, expires_at=T0 + timedelta(minutes=30),
        )  # fmt: skip
    found = store.open_followup("chat-20261201-m5", "E021", at=T0)
    assert found["request_id"] == "req-20261201-0002"
    statuses = sorted(f["status"] for f in store.followups())
    assert statuses == ["open", "superseded"]


def test_closing_a_follow_up_names_the_request_that_answered_it(store):
    store.save_followup(
        session_id="chat-20261201-m5", hr_user="E021", request_id="req-20261201-0001",
        route="meeting_request", fields={}, need="window",
        created_at=T0, expires_at=T0 + timedelta(minutes=30),
    )  # fmt: skip
    store.close_followup("req-20261201-0001", "merged", by_request="req-20261201-0002", at=T0)
    assert store.open_followup("chat-20261201-m5", "E021", at=T0) is None
    row = store.followups()[0]
    assert (row["status"], row["closed_by"]) == ("merged", "req-20261201-0002")


# --- the table definition ---


def test_pending_approvals_no_longer_points_at_the_unused_requests_table(tmp_path):
    path = tmp_path / "agent_state.db"
    AgentState.create(path).close()
    conn = sqlite3.connect(path)
    try:
        assert conn.execute("PRAGMA foreign_key_list(pending_approvals)").fetchall() == []
    finally:
        conn.close()


def test_an_old_empty_pending_approvals_table_is_rebuilt(tmp_path):
    path = tmp_path / "agent_state.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE requests (request_id TEXT PRIMARY KEY);"
        "CREATE TABLE pending_approvals (approval_id TEXT PRIMARY KEY, request_id TEXT NOT NULL "
        "REFERENCES requests (request_id), kind TEXT NOT NULL, requested_by TEXT NOT NULL, "
        "payload TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, decided_at TEXT);"
    )
    conn.close()
    with AgentState.create(path) as state:
        store = MeetingStore(state)
        propose(store)
        assert store.approval("prop-20261201-0001")["status"] == "pending"


def test_a_request_s_own_proposal_is_found_so_a_resume_reuses_its_id(store):
    propose(store)
    assert store.proposal_for_request("req-20261201-0001")["proposal_id"] == "prop-20261201-0001"
    assert store.proposal_for_request("req-20261201-0009") is None


def test_an_email_proposal_with_no_session_is_confirmed_from_any_chat_session_of_its_hr_user(store):
    propose(store, session_id=None)
    claim = store.claim_approval(
        "prop-20261201-0001", "s1", hr_user="E021", session_id="chat-20261201-x1",
        at=T0, request_id="req-20261201-0002",
    )  # fmt: skip
    assert claim.kind == "ok"
