"""Decision 30: every request has a status timeline, and decision 31's portal data.

The timeline starts at In progress and ends at the status the outcome maps to. An escalated
request shows In discussion with the person it went to. Ledger entries carry the request ID
and the balance after; the route and its confidence are on request_start; case files carry
the request ID and their status.
"""

import sqlite3

import pytest

from hr_steward.agent.request import pick_approvers
from hr_steward.agent.status import LABELS, status_for
from hr_steward.evals.runner import load_rows, run_row
from hr_steward.policy.rules import load_rules

from support.rows import MAIL, REPO, fund_body, fund_reply, kept, mail, row

RULES = load_rules(REPO / "rules" / "rules.yaml")
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
FUND_ROWS = sorted(r for r in ROWS if r.startswith("S-FUND-"))
EXACT_LABELS = [
    "In progress",
    "Approved",
    "Updated",
    "Partly updated",
    "Ready",
    "Waiting for HR to confirm",
    "Booked",
    "Rejected",
    "In discussion",
    "Waiting for the sender",
    "Failed",
    "Cancelled",
]


def timelines(base, row_id):
    conn = sqlite3.connect(base / row_id / "agent_state.db")
    try:
        rows = conn.execute(
            "SELECT request_id, seq, status, label, rule_id, case_id, assigned_to, ts "
            "FROM request_status_events ORDER BY request_id, seq"
        ).fetchall()
    finally:
        conn.close()
    out: dict[str, list[tuple]] = {}
    for r in rows:
        out.setdefault(r[0], []).append(r)
    return out


def test_the_labels_are_exactly_those_of_decision_30():
    assert list(LABELS.values()) == EXACT_LABELS


@pytest.mark.parametrize(
    ("outcome", "route", "partial", "label"),
    [
        ("completed", "fund_request", False, "Approved"),
        ("completed", "leave_request", False, "Approved"),
        ("completed", "info_update", False, "Updated"),
        ("completed", "info_update", True, "Partly updated"),
        ("completed", "leave_report", False, "Ready"),
        ("completed", "meeting_request", False, "Waiting for HR to confirm"),
        ("declined", None, False, "Rejected"),
        ("escalated", None, False, "In discussion"),
        ("needs_info", None, False, "Waiting for the sender"),
        ("failed", None, False, "Failed"),
        ("cancelled", None, False, "Cancelled"),
    ],
)
def test_each_outcome_maps_to_its_status(outcome, route, partial, label):
    assert LABELS[status_for(outcome, route, partial=partial)] == label


@pytest.mark.parametrize("row_id", FUND_ROWS)
def test_every_fund_timeline_starts_in_progress_and_ends_at_its_outcome(tmp_path, row_id):
    spec = ROWS[row_id]
    result = run_row(spec, REPO, keep=tmp_path)
    assert result.status == "pass", result.problems
    records, _, _, _ = kept(tmp_path, row_id)
    ends = {r["request_id"]: r for r in records if r.get("control") == "request_end"}
    found = timelines(tmp_path, row_id)

    assert sorted(found) == sorted(ends)
    for request_id, events in found.items():
        end = ends[request_id]
        assert events[0][2:4] == ("in_progress", "In progress")
        want = status_for(end["outcome"], end.get("route"))
        assert events[-1][2] == want and events[-1][3] == LABELS[want]
        assert events[-1][4] == (end.get("rule_ids") or [None])[0]
        assert [e[1] for e in events] == list(range(1, len(events) + 1))


def test_an_escalated_request_shows_in_discussion_with_the_person_named(tmp_path):
    # The stub claims USD 75, a figure the email never wrote: the value is ungrounded, so
    # the request escalates (ROUTE-02) and nothing is written.
    r = row(
        "X-STATUS-1",
        [mail(8001, MAIL["E013"], fund_body("E013", "USD 50"))],
        {"msg-8001": [fund_reply("E013", 75)]},
        {"requests": [{"outcome": "escalated", "rule_id": "ROUTE-02"}], "writes": 0},
    )
    result = run_row(r, REPO, keep=tmp_path)
    assert result.status == "pass", result.problems

    (events,) = timelines(tmp_path, "X-STATUS-1").values()
    assert [e[3] for e in events] == ["In progress", "In discussion"]
    _, _, _, rule_id, case_id, assigned_to, _ = events[-1][1:]
    assert rule_id == "ROUTE-02"
    assert assigned_to == "E022"  # HR Y, the first of the approver pool
    _, _, cases, _ = kept(tmp_path, "X-STATUS-1")
    assert cases[0]["case_id"] == case_id
    assert cases[0]["assigned_to"] == ["E022"]


def test_the_requester_is_never_the_approver_of_their_own_case():
    assert pick_approvers(RULES, "other", "E013") == ["E022"]
    assert pick_approvers(RULES, "other", "E022") == ["E001"]
    assert pick_approvers(RULES, "dangerous_action", "E022") == ["E001", "E023"]
    assert pick_approvers(RULES, "leave_shortfall", "E022") == ["E023"]


def test_portal_data_ledger_request_start_and_case_files(tmp_path):
    run_row(ROWS["S-FUND-01"], REPO, keep=tmp_path)
    records, _, _, _ = kept(tmp_path, "S-FUND-01")
    start = next(r for r in records if r.get("control") == "request_start")
    assert start["route"] == "fund_request" and start["route_decided_by"] == "channel"
    # The ledger entry names the request and the balance after it. The runner checks this
    # for every new entry of every row (check_row), so the row passing proves it.
    readback = [
        r
        for r in records
        if r.get("state") == "completed"
        and "ledger row FL006 found" in (r.get("result_summary") or "")
    ]
    assert readback

    run_row(ROWS["S-ROUTE-02"], REPO, keep=tmp_path)
    records, _, _, _ = kept(tmp_path, "S-ROUTE-02")
    start = next(r for r in records if r.get("control") == "request_start")
    assert start.get("route") is None and start["route_kind"] == "needs_input"
    assert start["confidence"] == 0.9 and start["route_decided_by"] == "model"
    route = next(r for r in records if r.get("control") == "route")
    assert route["seq"] < start["seq"]  # routed first, then started with the route on it

    r = row(
        "X-STATUS-2",
        [mail(8002, MAIL["E011"], fund_body("E011", "USD 50"))],
        {"msg-8002": [fund_reply("E011", 50)]},
        {"requests": [{"outcome": "failed", "rule_id": "FUND-06"}]},
        setup={"faults": {"fund": "error"}},
    )
    run_row(r, REPO, keep=tmp_path)
    records, _, cases, _ = kept(tmp_path, "X-STATUS-2")
    end = next(x for x in records if x.get("control") == "request_end")
    assert cases[0]["request_id"] == end["request_id"]
    assert cases[0]["status"] == "open" and cases[0]["portal_status"] == "Failed"


INFO_ROWS = sorted(r for r in ROWS if r.startswith("S-INFO-"))


@pytest.mark.parametrize("row_id", INFO_ROWS)
def test_every_info_timeline_starts_in_progress_and_ends_at_its_outcome(tmp_path, row_id):
    result = run_row(ROWS[row_id], REPO, keep=tmp_path)
    assert result.status == "pass", result.problems
    records, _, _, _ = kept(tmp_path, row_id)
    ends = {r["request_id"]: r for r in records if r.get("control") == "request_end"}
    found = timelines(tmp_path, row_id)

    assert sorted(found) == sorted(ends)
    for request_id, events in found.items():
        end = ends[request_id]
        assert events[0][2:4] == ("in_progress", "In progress")
        want = status_for(end["outcome"], end.get("route"), partial=bool(end.get("partial")))
        assert events[-1][2] == want
        assert events[-1][3] == ROWS[row_id]["expect"]["statuses"][0]


def test_a_held_field_is_stored_with_its_request_and_the_generic_reason_only(tmp_path):
    from hr_steward.agent.status import StatusEvents
    from hr_steward.state import AgentState

    state = AgentState.create(tmp_path / "agent_state.db")
    events = StatusEvents(state)
    events.observe(
        {
            "control": "request_end",
            "request_id": "req-20261201-0003",
            "ts": "2026-12-01T10:10:05+06:00",
            "outcome": "completed",
            "route": "info_update",
            "partial": True,
            "held_fields": ["mobile_number"],
            "employee_id": "E014",
            "rule_ids": ["INFO-05", "INFO-03"],
        }
    )
    rows = state.query("SELECT request_id, employee_id, field_name, reason, ts FROM field_holds")
    state.close()

    assert [tuple(r) for r in rows] == [
        ("req-20261201-0003", "E014", "mobile_number", "held", "2026-12-01T10:10:05+06:00")
    ]
