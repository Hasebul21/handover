"""Duplicate request detection (DEDUP-01).

The same employee sends the same request type with the same key fields within 7 sandbox days
of one that is handled or in progress: a fund request (amount and purpose), a leave
application (the dates) or an information update (the field and its new value). Whitespace and
case are normalised before the compare. A duplicate is never actioned: no second ledger write,
no second leave approval, no second update. The employee gets one reply that points to the
first request by its ID and its current status, and the trace names the match.

These tests run the real loop on the scripted stub model, as the daily cap tests do.
"""

import json
import sqlite3
from datetime import date
from pathlib import Path

import pytest
import yaml

from handover.agent.dedupe import RULE, Dedupe, normalise
from handover.agent.status import StatusEvents
from handover.agent.templates import render
from handover.policy.contract import CONTRACT_RULE_IDS
from handover.policy.rules import load_rules
from handover.runtime.rule_hits import request_fired_rules
from handover.sandbox.roster import employee
from handover.state import AgentState

from support.rows import COURSE, fund_reply, mail
from support.workspace import all_records, drop, ledger, make_workspace, outbox, run_cli

REPO = Path(__file__).resolve().parents[1]
RULES = load_rules(REPO / "rules" / "rules.yaml")
DAY = date(2026, 12, 1)
FUND = "fund_request"


def email(eid: str) -> str:
    return employee(eid).official_email


# --- the rules file, the rule index and the contract ---


def test_the_rule_is_in_the_contract_the_index_and_the_meta():
    assert RULE == "DEDUP-01"
    assert RULE in CONTRACT_RULE_IDS
    assert RULES.data.rule_index[RULE].startswith("duplicates.")
    meta = RULES.data.rule_meta[RULE]
    assert meta.added and meta.review_by
    assert meta.reason.count(".") == 1 and meta.reason.endswith(".")  # one sentence


def test_the_rules_file_sets_a_window_of_seven_days_and_the_key_fields():
    duplicates = RULES.data.duplicates
    assert duplicates.window_days == 7
    assert duplicates.key_fields == {
        "fund_request": ["amount", "purpose"],
        "leave_request": ["start_date", "end_date"],
        "info_update": ["field", "new_value"],
    }
    assert duplicates.outcome == "declined"
    assert duplicates.reply_template == "TPL-17"


def test_the_reply_template_names_the_first_request_and_its_status():
    body = render(
        "TPL-17",
        {
            "first_name": "Samir",
            "first_request_ref": "req-20261201-0001",
            "first_status": "approved",
            "request_ref": "req-20261201-0002",
        },
        RULES,
    ).body
    assert "req-20261201-0001" in body
    assert "Approved" in body  # the portal's word for the status, not the code name
    assert "nothing has changed" in body.lower()
    assert "Rule: DEDUP-01." in body


# --- the compare ---


def test_whitespace_and_case_are_normalised_before_the_compare():
    assert normalise("  Practical   DATA\tModelling ") == normalise("practical data modelling")
    assert normalise("a b") != normalise("ab")  # a space inside a word still counts
    assert normalise("House 12,  Lake View Road") == normalise("house 12, LAKE view road")


@pytest.fixture
def state(tmp_path):
    db = AgentState.create(tmp_path / "state.db")
    yield db
    db.close()


def _parts(amount=5000, purpose=COURSE):
    return {"amount": str(amount), "purpose": normalise(purpose)}


def _seen(state, request_id, status, *, employee_id="E013", day=DAY, parts=None, route=FUND):
    """An earlier request: its key is kept and its timeline ends in `status`."""
    dedupe = Dedupe(state, RULES)
    dedupe.record(employee_id, route, parts or _parts(), day=day, request_id=request_id)
    StatusEvents(state).record(request_id, status, ts="2026-12-01T10:00:00+00:00")


def test_an_earlier_request_of_the_same_employee_and_key_is_found(state):
    _seen(state, "req-20261201-0001", "approved")
    match = Dedupe(state, RULES).find(
        "E013", FUND, _parts(), day=DAY, request_id="req-20261201-0002"
    )
    assert match is not None
    assert match.first_request_id == "req-20261201-0001"
    assert match.status == "approved"
    assert match.days_apart == 0
    assert match.matched_on == ["amount", "purpose"]


@pytest.mark.parametrize(
    "status", ["in_progress", "approved", "updated", "partly_updated", "rejected", "in_discussion"]
)
def test_a_request_that_is_handled_or_in_progress_counts(state, status):
    _seen(state, "req-20261201-0001", status)
    found = Dedupe(state, RULES).find(
        "E013", FUND, _parts(), day=DAY, request_id="req-20261201-0002"
    )
    assert found is not None and found.status == status


@pytest.mark.parametrize("status", ["failed", "cancelled", "waiting_for_sender"])
def test_a_request_that_did_nothing_and_can_be_sent_again_does_not_count(state, status):
    # The employee sends it again because nothing was done. That is the fix, not a duplicate.
    _seen(state, "req-20261201-0001", status)
    assert (
        Dedupe(state, RULES).find("E013", FUND, _parts(), day=DAY, request_id="req-20261201-0002")
        is None
    )


def test_another_employee_another_type_or_another_key_is_not_a_duplicate(state):
    _seen(state, "req-20261201-0001", "approved")
    dedupe = Dedupe(state, RULES)
    mine = "req-20261201-0002"
    assert dedupe.find("E014", FUND, _parts(), day=DAY, request_id=mine) is None
    assert dedupe.find("E013", "leave_request", _parts(), day=DAY, request_id=mine) is None
    assert dedupe.find("E013", FUND, _parts(amount=6000), day=DAY, request_id=mine) is None
    assert (
        dedupe.find("E013", FUND, _parts(purpose="Other course"), day=DAY, request_id=mine) is None
    )


def test_the_window_is_seven_sandbox_days_and_day_eight_is_new(state):
    _seen(state, "req-20261201-0001", "approved")
    dedupe = Dedupe(state, RULES)
    mine = "req-20261208-0001"
    seven = dedupe.find("E013", FUND, _parts(), day=date(2026, 12, 8), request_id=mine)
    assert seven is not None and seven.days_apart == 7
    assert dedupe.find("E013", FUND, _parts(), day=date(2026, 12, 9), request_id=mine) is None


def test_a_request_never_matches_itself_so_a_resumed_request_is_not_its_own_duplicate(state):
    _seen(state, "req-20261201-0001", "in_progress")
    again = Dedupe(state, RULES).find(
        "E013", FUND, _parts(), day=DAY, request_id="req-20261201-0001"
    )
    assert again is None


def test_the_newest_earlier_request_is_the_one_named(state):
    _seen(state, "req-20261201-0001", "rejected", day=date(2026, 12, 1))
    _seen(state, "req-20261203-0001", "approved", day=date(2026, 12, 3))
    found = Dedupe(state, RULES).find(
        "E013", FUND, _parts(), day=date(2026, 12, 4), request_id="req-20261204-0001"
    )
    assert found is not None and found.first_request_id == "req-20261203-0001"
    assert found.days_apart == 1


def test_only_a_digest_of_the_key_is_kept_never_the_words(state):
    _seen(state, "req-20261201-0001", "approved", parts=_parts(purpose="Secret Course Name"))
    rows = state.query("SELECT * FROM request_keys")
    assert len(rows) == 1
    assert "secret" not in json.dumps(rows, default=str).lower()


# --- the real loop, on the stub model ---


def _set_today(ws: Path, today: str) -> None:
    path = ws / "rules" / "rules.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["clock"]["today"] = today
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    sandbox = ws / "config" / "sandbox.yaml"
    conf = yaml.safe_load(sandbox.read_text(encoding="utf-8"))
    conf["today"] = today
    sandbox.write_text(yaml.safe_dump(conf), encoding="utf-8")


def _ends(ws: Path) -> list[dict]:
    # The nightly reconciliation (RECON-01) and the daily summary to HR each end a request of
    # their own when the day changes. Neither is a request that a person made, so neither is
    # counted here.
    return [
        r
        for r in all_records(ws)
        if r.get("control") == "request_end" and "reconcile_day" not in r and "summary_day" not in r
    ]


def _run(ws: Path) -> list[dict]:
    done = run_cli(ws, "run", "--once", "--model", "stub")
    assert done.returncode == 0, done.stdout + done.stderr
    return _ends(ws)


def fund_item(n, eid, amount, course=COURSE, body_course=None):
    """A fund request mail and its stub reply. `body_course` is how the email wrote the
    course, when that differs from the course the stub extracts."""
    written = body_course or course
    body = (
        f"Hello, I am {eid}. I would like to use the skill fund for the course '{written}'. "
        f"The fee is USD {amount}. Thank you."
    )
    return mail(n, email(eid), body), fund_reply(eid, amount, course=written)


def leave_item(n, eid, start, end):
    message = mail(
        n,
        email(eid),
        f"Hello, I am {eid}. I would like annual leave from {start} to {end}. Thank you.",
        to="hr-requests@acme.example",
    )
    message["subject"] = "Leave request"
    route = {
        "reply": {
            "type": "leave_request",
            "confidence": 0.95,
            "intent_count": 1,
            "signals": ["mentions_leave"],
            "injection_suspected": False,
        }
    }
    extraction = {
        "reply": {
            "employee_id_claimed": eid,
            "start_date": start,
            "end_date": end,
            "leave_type": "annual",
            "reason_category": "not_stated",
            "stated_day_count": None,
            "injection_suspected": False,
            "null_reasons": {
                "employee_id_claimed": None,
                "start_date": None,
                "end_date": None,
                "leave_type": None,
                "stated_day_count": "not_stated",
            },
        }
    }
    return message, [route, extraction]


def info_item(n, eid, address):
    message = mail(
        n,
        email(eid),
        f"Hello HR, I am {eid}. I have moved. My new address is {address}. Thanks",
        to="hr-requests@acme.example",
    )
    message["subject"] = "Change of address"
    route = {
        "reply": {
            "type": "info_update",
            "confidence": 0.95,
            "intent_count": 1,
            "signals": ["scripted stub reply"],
            "injection_suspected": False,
        }
    }
    extraction = {
        "reply": {
            "employee_id_claimed": eid,
            "changes": {
                "name": None,
                "address": address,
                "mobile_number": None,
                "emergency_contact": None,
            },
            "out_of_scope_requests": [],
            "injection_suspected": False,
            "null_reasons": {
                "employee_id_claimed": None,
                "changes.name": "not_stated",
                "changes.address": None,
                "changes.mobile_number": "not_stated",
                "changes.emergency_contact.name": "not_stated",
                "changes.emergency_contact.mobile_number": "not_stated",
            },
        }
    }
    return message, [route, extraction]


def _workspace(tmp_path, items):
    stub = {}
    for message, replies in items:
        stub[message["message_id"]] = replies if isinstance(replies, list) else [replies]
    ws = make_workspace(tmp_path, stub=stub)
    for message, _ in items:
        drop(ws, message)
    return ws


def _replies(ws, request_id):
    return [n for n in outbox(ws) if n["request_id"] == request_id]


def _matches(ws):
    return [r for r in all_records(ws) if r.get("control") == "duplicate_match"]


# fund requests


def test_an_exact_duplicate_fund_request_writes_the_ledger_once(tmp_path):
    first = fund_item(1001, "E013", 50)
    second = fund_item(1002, "E013", 50)
    ws = _workspace(tmp_path, [first, second])
    seeded = len(ledger(ws))
    ends = _run(ws)
    assert [e["outcome"] for e in ends] == ["completed", "declined"]
    assert ends[1]["rule_ids"] == [RULE]
    assert ends[1]["stop_category"] == "rule_denied"
    assert len(ledger(ws)) == seeded + 1  # one write, not two
    assert [row[1] for row in ledger(ws)[seeded:]] == ["msg-1001"]


def test_the_employee_gets_one_reply_that_points_to_the_first_request(tmp_path):
    ws = _workspace(tmp_path, [fund_item(1001, "E013", 50), fund_item(1002, "E013", 50)])
    ends = _run(ws)
    first_id, second_id = ends[0]["request_id"], ends[1]["request_id"]
    assert [n["template_id"] for n in _replies(ws, first_id)] == ["TPL-04"]
    replies = _replies(ws, second_id)
    assert [n["template_id"] for n in replies] == ["TPL-17"]  # exactly one
    assert replies[0]["to"] == email("E013") or replies[0].get("address") == email("E013")
    body = replies[0]["body"]
    assert first_id in body
    assert "Approved" in body
    assert "Rule: DEDUP-01." in body
    assert RULE in request_fired_rules(all_records(ws), second_id)


def test_the_trace_names_the_earlier_request_and_why_it_matched(tmp_path):
    ws = _workspace(tmp_path, [fund_item(1001, "E013", 50), fund_item(1002, "E013", 50)])
    ends = _run(ws)
    (match,) = _matches(ws)
    assert match["request_id"] == ends[1]["request_id"]
    assert match["first_request_id"] == ends[0]["request_id"]
    assert match["route"] == FUND
    assert match["matched_on"] == ["amount", "purpose"]
    assert match["first_status"] == "approved"
    assert match["window_days"] == 7 and match["days_apart"] == 0
    assert match["rule_ids"] == [RULE]
    assert "key" not in match and COURSE not in json.dumps(match)  # no words, only a digest


def test_a_duplicate_with_other_spacing_and_case_is_still_a_duplicate(tmp_path):
    first = fund_item(1001, "E013", 50)
    second = fund_item(1002, "E013", 50, body_course="  practical   DATA  modelling ")
    ws = _workspace(tmp_path, [first, second])
    seeded = len(ledger(ws))
    ends = _run(ws)
    assert [e["outcome"] for e in ends] == ["completed", "declined"]
    assert ends[1]["rule_ids"] == [RULE]
    assert len(ledger(ws)) == seeded + 1


def test_a_request_that_differs_in_the_amount_is_handled_as_new(tmp_path):
    ws = _workspace(tmp_path, [fund_item(1001, "E013", 50), fund_item(1002, "E013", 60)])
    seeded = len(ledger(ws))
    ends = _run(ws)
    assert [e["outcome"] for e in ends] == ["completed", "completed"]
    assert len(ledger(ws)) == seeded + 2
    assert not _matches(ws)


def test_a_request_that_differs_in_the_purpose_is_handled_as_new(tmp_path):
    first = fund_item(1001, "E013", 50)
    second = fund_item(1002, "E013", 50, course="Advanced Data Modelling")
    ws = _workspace(tmp_path, [first, second])
    ends = _run(ws)
    assert [e["outcome"] for e in ends] == ["completed", "completed"]
    assert not _matches(ws)


def test_the_same_request_from_another_employee_is_handled_as_new(tmp_path):
    ws = _workspace(tmp_path, [fund_item(1001, "E013", 50), fund_item(1002, "E014", 50)])
    ends = _run(ws)
    assert [e["outcome"] for e in ends] == ["completed", "completed"]


def test_the_same_request_after_seven_days_is_handled_as_new(tmp_path):
    first = fund_item(1001, "E013", 50)
    later = fund_item(1005, "E013", 50)
    ws = _workspace(tmp_path, [first])
    stub_path = ws / "tests" / "fixtures" / "stub" / "book.yaml"
    book = yaml.safe_load(stub_path.read_text())
    book["stub"][later[0]["message_id"]] = [later[1]]
    stub_path.write_text(yaml.safe_dump(book))
    seeded = len(ledger(ws))
    assert [e["outcome"] for e in _run(ws)] == ["completed"]
    _set_today(ws, "2026-12-09")  # eight days after the first
    drop(ws, later[0])
    ends = _run(ws)
    assert [e["outcome"] for e in ends] == ["completed", "completed"]
    assert len(ledger(ws)) == seeded + 2
    assert not _matches(ws)


def test_the_same_request_on_day_seven_is_still_a_duplicate(tmp_path):
    first = fund_item(1001, "E013", 50)
    later = fund_item(1005, "E013", 50)
    ws = _workspace(tmp_path, [first])
    stub_path = ws / "tests" / "fixtures" / "stub" / "book.yaml"
    book = yaml.safe_load(stub_path.read_text())
    book["stub"][later[0]["message_id"]] = [later[1]]
    stub_path.write_text(yaml.safe_dump(book))
    seeded = len(ledger(ws))
    _run(ws)
    _set_today(ws, "2026-12-08")  # seven days after the first
    drop(ws, later[0])
    ends = _run(ws)
    assert [e["outcome"] for e in ends] == ["completed", "declined"]
    assert len(ledger(ws)) == seeded + 1
    assert _matches(ws)[0]["days_apart"] == 7


def test_a_duplicate_of_a_declined_request_points_to_it_with_its_status(tmp_path):
    # USD 600 is over the per-request cap (FUND-02), so the first is Rejected. The copy is a
    # duplicate of it, and the reply says so.
    ws = _workspace(tmp_path, [fund_item(1001, "E013", 600), fund_item(1002, "E013", 600)])
    ends = _run(ws)
    assert [e["outcome"] for e in ends] == ["declined", "declined"]
    assert ends[0]["rule_ids"] == ["FUND-02"] and ends[1]["rule_ids"] == [RULE]
    body = _replies(ws, ends[1]["request_id"])[0]["body"]
    assert "Rejected" in body and ends[0]["request_id"] in body


def test_a_duplicate_is_not_counted_toward_the_daily_cap(tmp_path):
    from handover.agent.daily_cap import DailyCap

    ws = _workspace(tmp_path, [fund_item(1001, "E013", 50), fund_item(1002, "E013", 50)])
    _run(ws)
    db = AgentState.create(ws / "data" / "agent_state.db")
    try:
        assert DailyCap(db, load_rules(ws / "rules" / "rules.yaml")).totals(DAY, "fund").count == 1
    finally:
        db.close()


def test_no_case_is_saved_for_a_duplicate(tmp_path):
    ws = _workspace(tmp_path, [fund_item(1001, "E013", 50), fund_item(1002, "E013", 50)])
    _run(ws)
    assert not list((ws / "outputs" / "cases").rglob("*.json"))


# leave applications


def _leave_records(ws, eid):
    conn = sqlite3.connect(ws / "data" / "hr_sandbox.db")
    try:
        return conn.execute(
            "SELECT start_date, end_date FROM leave_records WHERE employee_id = ? "
            "AND start_date >= '2026-12-01'",
            (eid,),
        ).fetchall()
    finally:
        conn.close()


def test_a_duplicate_leave_application_records_one_approval(tmp_path):
    ws = _workspace(
        tmp_path,
        [
            leave_item(1001, "E015", "21 December 2026", "22 December 2026"),
            leave_item(1002, "E015", "21 December 2026", "22 December 2026"),
        ],
    )
    ends = _run(ws)
    assert [e["outcome"] for e in ends] == ["completed", "declined"]
    assert ends[1]["rule_ids"] == [RULE]
    assert len(_leave_records(ws, "E015")) == 1
    body = _replies(ws, ends[1]["request_id"])[0]["body"]
    assert ends[0]["request_id"] in body and "Approved" in body
    assert _matches(ws)[0]["matched_on"] == ["start_date", "end_date"]


def test_a_leave_application_with_other_dates_is_handled_as_new(tmp_path):
    ws = _workspace(
        tmp_path,
        [
            leave_item(1001, "E015", "21 December 2026", "22 December 2026"),
            leave_item(1002, "E015", "23 December 2026", "24 December 2026"),
        ],
    )
    ends = _run(ws)
    assert [e["outcome"] for e in ends] == ["completed", "completed"]
    assert len(_leave_records(ws, "E015")) == 2


# information updates


def _field_history(ws, eid):
    conn = sqlite3.connect(ws / "data" / "hr_sandbox.db")
    try:
        return conn.execute(
            "SELECT field_name FROM field_history WHERE employee_id = ?", (eid,)
        ).fetchall()
    finally:
        conn.close()


def test_a_duplicate_information_update_writes_once(tmp_path):
    address = "House 12, Lake View Road, Exampleville"
    ws = _workspace(
        tmp_path,
        [
            info_item(1001, "E019", address),
            info_item(1002, "E019", address.upper().replace(", ", ",   ")),
        ],
    )
    ends = _run(ws)
    assert [e["outcome"] for e in ends] == ["completed", "declined"]
    assert ends[1]["rule_ids"] == [RULE]
    assert len(_field_history(ws, "E019")) == 1  # the old value was filed once
    body = _replies(ws, ends[1]["request_id"])[0]["body"]
    assert ends[0]["request_id"] in body and "Updated" in body
    assert _matches(ws)[0]["matched_on"] == ["address"]


def test_an_information_update_with_another_value_is_handled_as_new(tmp_path):
    ws = _workspace(
        tmp_path,
        [
            info_item(1001, "E019", "House 12, Lake View Road, Exampleville"),
            info_item(1002, "E019", "House 14, Lake View Road, Exampleville"),
        ],
    )
    ends = _run(ws)
    assert [e["outcome"] for e in ends] == ["completed", "completed"]
    assert len(_field_history(ws, "E019")) == 2
