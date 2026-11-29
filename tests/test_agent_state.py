"""The agent's own database: message keys, requests, cases, approvals and runs.

It holds IDs, rule IDs and masked values only. The agent never opens the HR database.
"""

import sqlite3

import pytest

from handover.state import AgentState, StateError

CHANNEL = "inbox:hr-requests@acme.example"
TABLES = {
    "processed_messages",
    "requests",
    "cases",
    "pending_approvals",
    "runs",
    "inbox_files",
    # Step 4: message claims with a payload fingerprint, ID counters, case IDs per request.
    "message_claims",
    "id_counters",
    "request_cases",
    # Decision 30: the status timeline of each request.
    "request_status_events",
    # Step 6a: the head anchor of each finished run's hash chain.
    "trace_heads",
    # Step 6a: chat messages told once that the service is busy (BUDGET-12).
    "busy_replies",
    # Decision 31: fields an information update held, with the generic reason only.
    "field_holds",
    # Step 8: one row per monthly report run (decision 31), and the month the loop last saw.
    "reports",
    "loop_marks",
    # Step 9: meeting proposals and booked meetings (decision 31), and chat follow-ups.
    "meeting_proposals",
    "meeting_events",
    "chat_followups",
    # DEDUP-01: the digest of each request's key, to tell a duplicate from a new request.
    "request_keys",
    # LEAVE-09: leave cases that went to HR, and the one reminder each may get.
    "waiting_cases",
}


@pytest.fixture
def state(tmp_path):
    with AgentState.create(tmp_path / "agent_state.db") as opened:
        yield opened


def claim(state, message_id="msg-0001", channel=CHANNEL):
    return state.claim_message(
        message_id, channel, "2026-12-01T10:05:00+06:00", "run-20261201-0001", "req-20261201-0001"
    )


def test_a_new_state_file_has_every_table_and_all_are_empty(state):
    names = {r[0] for r in state.query("SELECT name FROM sqlite_master WHERE type = 'table'")}

    assert names == TABLES
    for table in TABLES:
        assert state.query(f"SELECT COUNT(*) FROM {table}")[0][0] == 0


def test_the_first_claim_of_a_message_id_wins_and_a_repeat_loses(state):
    assert claim(state) is True
    assert claim(state) is False
    assert claim(state, "msg-0002") is True


def test_a_repeat_loses_whatever_channel_it_comes_from(state):
    assert claim(state) is True
    assert claim(state, channel="inbox:skill-funds@acme.example") is False


def test_a_claim_is_recorded_with_its_run_and_request_and_no_outcome(state):
    claim(state)

    assert state.query("SELECT * FROM processed_messages") == [
        (
            "msg-0001",
            CHANNEL,
            "2026-12-01T10:05:00+06:00",
            "run-20261201-0001",
            "req-20261201-0001",
            None,
        )
    ]


def test_a_known_message_is_known_and_an_unknown_one_is_not(state):
    claim(state)

    assert state.is_message_known("msg-0001") is True
    assert state.is_message_known("msg-0002") is False


def test_a_channel_outside_the_three_is_an_error_not_a_duplicate(state):
    with pytest.raises(sqlite3.IntegrityError):
        claim(state, channel="inbox:ceo@acme.example")

    assert state.is_message_known("msg-0001") is False


def test_a_file_is_unhandled_until_it_is_marked(state):
    assert state.file_handled("20261201T040500Z-0001.json") is False

    state.mark_file("20261201T040500Z-0001.json", "claimed", "msg-0001")

    assert state.file_handled("20261201T040500Z-0001.json") is True
    assert state.file_handled("20261201T040500Z-0002.json") is False


@pytest.mark.parametrize("disposition", ["claimed", "duplicate", "unreadable", "oversized"])
def test_each_disposition_is_accepted(state, disposition):
    state.mark_file("a.json", disposition)

    assert state.query("SELECT disposition FROM inbox_files") == [(disposition,)]


def test_an_unknown_disposition_is_refused(state):
    with pytest.raises(sqlite3.IntegrityError):
        state.mark_file("a.json", "ignored")


def test_marking_a_file_twice_keeps_the_first_mark(state):
    state.mark_file("a.json", "claimed", "msg-0001")
    state.mark_file("a.json", "duplicate", "msg-0001")

    assert state.query("SELECT disposition FROM inbox_files") == [("claimed",)]


def test_a_file_mark_can_carry_a_time(state):
    state.mark_file("a.json", "unreadable", handled_at="2026-12-01T10:06:00+06:00")

    assert state.query("SELECT handled_at FROM inbox_files") == [("2026-12-01T10:06:00+06:00",)]


def test_state_survives_closing_and_reopening(tmp_path):
    path = tmp_path / "agent_state.db"
    with AgentState.create(path) as first:
        claim(first)
        first.mark_file("a.json", "claimed", "msg-0001")

    with AgentState.create(path) as again:
        assert again.is_message_known("msg-0001") is True
        assert again.file_handled("a.json") is True


def test_creating_over_existing_state_keeps_it_unless_told_to_replace_it(tmp_path):
    path = tmp_path / "agent_state.db"
    with AgentState.create(path) as first:
        claim(first)

    with AgentState.create(path, replace=True) as fresh:
        assert fresh.is_message_known("msg-0001") is False
        assert fresh.query("SELECT COUNT(*) FROM processed_messages")[0][0] == 0


def test_a_file_that_is_not_a_database_is_never_replaced(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("my notes")

    with pytest.raises(StateError, match="not a SQLite database"):
        AgentState.create(path, replace=True)

    assert path.read_text() == "my notes"


def test_a_request_needs_a_claimed_message_and_a_run(state):
    insert = (
        "INSERT INTO requests (request_id, message_id, route, outcome, employee_id, rule_ids, "
        "created_at, run_id) VALUES ('req-20261201-0001', 'msg-0001', 'fund_request', NULL, "
        "'E011', '[]', '2026-12-01T10:05:01+06:00', 'run-20261201-0001')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        state.execute(insert)  # no message and no run yet

    claim(state)
    state.execute(
        "INSERT INTO runs (run_id, kind, started_at, trace_path) "
        "VALUES ('run-20261201-0001', 'inbox', '2026-12-01T10:00:00+06:00', 'traces/x.jsonl')"
    )
    state.execute(insert)

    assert state.query("SELECT outcome FROM requests") == [(None,)]


def test_only_one_report_run_per_month_can_be_open(state):
    open_run = (
        "INSERT INTO runs (run_id, kind, report_month, started_at, trace_path) "
        "VALUES ('{id}', 'report', '2026-11', '2026-12-01T10:00:00+06:00', 'traces/x.jsonl')"
    )
    state.execute(open_run.format(id="run-20261201-0001"))
    with pytest.raises(sqlite3.IntegrityError):
        state.execute(open_run.format(id="run-20261201-0002"))

    state.execute(
        "UPDATE runs SET ended_at = '2026-12-01T10:30:00+06:00', outcome = 'completed' "
        "WHERE run_id = 'run-20261201-0001'"
    )
    state.execute(open_run.format(id="run-20261201-0002"))  # allowed once the first has ended


def test_the_tables_hold_no_personal_columns(state):
    banned = (
        "email", "full_name", "address", "mobile", "phone", "body", "subject", "salary",
        "medical", "absence_reason",
    )  # fmt: skip
    for table in TABLES:
        for _, column, *_ in state.query(f"PRAGMA table_info({table})"):
            assert not any(word in column for word in banned), (table, column)


def test_the_enums_are_the_contract_ones(state):
    for bad in (
        "INSERT INTO runs (run_id, kind, started_at, trace_path) VALUES ('r', 'cron', 't', 'p')",
        "INSERT INTO runs (run_id, kind, started_at, outcome, trace_path) "
        "VALUES ('r', 'inbox', 't', 'cancelled', 'p')",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            state.execute(bad)
