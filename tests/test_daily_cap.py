"""The daily agent-wide cap (DAILY-01): a total for the whole agent for one day.

The cap counts what the agent approved on its own, across every employee: fund approvals
(a count and a USD value) and leave approvals (a count). It sits on top of the per-request
cap and the yearly limits, which still apply first. A request over the cap is not approved
by the agent: it goes to HR as a case, nothing changes, and the request is not counted. The
day comes from the one function that decides "today", so the totals reset on the next day.
"""

import json
from datetime import date
from pathlib import Path

import pytest
import yaml

from handover import clock
from handover.agent.daily_cap import DailyCap
from handover.policy.contract import CONTRACT_RULE_IDS
from handover.policy.rules import load_rules
from handover.runtime.rule_hits import request_fired_rules
from handover.sandbox.roster import employee
from handover.state import AgentState

from support.rows import fund_body, fund_reply, mail
from support.workspace import all_records, drop, ledger, make_workspace, outbox, run_cli

REPO = Path(__file__).resolve().parents[1]
RULES = load_rules(REPO / "rules" / "rules.yaml")
DAY = date(2026, 12, 1)
NEXT_DAY = date(2026, 12, 2)
# Employees with a full fund balance of USD 1,000 and 20 days of leave, none of them special.
PEOPLE = ["E013", "E014", "E015", "E018", "E019", "E020", "E021", "E023"]


def email(eid: str) -> str:
    return employee(eid).official_email


# --- the rules file, the rule index and the contract ---


def test_the_rules_file_sets_the_daily_totals_and_says_why():
    cap = RULES.data.daily_cap
    assert cap.fund.max_count == 10
    assert cap.fund.max_usd == 2500
    assert cap.leave.max_count == 10
    assert cap.over_cap_outcome == "escalated"
    text = (REPO / "rules" / "rules.yaml").read_text(encoding="utf-8")
    start = text.index("\ndaily_cap:")
    assert "25 employees" in text[start : start + 1200]


def test_the_new_rule_is_in_the_contract_the_index_and_the_meta():
    assert "DAILY-01" in CONTRACT_RULE_IDS
    assert RULES.data.rule_index["DAILY-01"].startswith("daily_cap.")
    assert "DAILY-01" in RULES.data.rule_meta


def test_the_daily_fund_value_holds_at_least_one_request_at_the_per_request_cap():
    fund = RULES.data.fund
    assert RULES.data.daily_cap.fund.max_usd >= fund.cap_per_request


# --- the counter ---


@pytest.fixture
def cap(tmp_path):
    state = AgentState.create(tmp_path / "state.db")
    yield DailyCap(state, RULES)
    state.close()


def test_the_counter_counts_each_request_once(cap):
    assert cap.totals(DAY, "fund").count == 0
    cap.record(DAY, "fund", "req-20261201-0001", 5000)
    cap.record(DAY, "fund", "req-20261201-0001", 5000)  # a resumed request writes it again
    cap.record(DAY, "fund", "req-20261201-0002", 2500)
    totals = cap.totals(DAY, "fund")
    assert (totals.count, totals.cents) == (2, 7500)
    assert cap.totals(DAY, "leave").count == 0


def test_the_counter_says_which_limit_a_request_would_pass(cap):
    for n in range(9):
        cap.record(DAY, "leave", f"req-20261201-{n + 1:04d}", 0)
    assert cap.over(DAY, "leave") is None
    cap.record(DAY, "leave", "req-20261201-0010", 0)
    assert cap.over(DAY, "leave") == "count"
    assert cap.over(DAY, "fund", 250_000) is None
    assert cap.over(DAY, "fund", 250_001) == "amount"
    for n in range(10):
        cap.record(DAY, "fund", f"req-20261201-{n + 20:04d}", 100)
    assert cap.over(DAY, "fund", 100) == "count"


def test_the_totals_reset_on_the_next_day(cap):
    cap.record(DAY, "fund", "req-20261201-0001", 250_000)
    assert cap.over(DAY, "fund", 100) == "amount"
    assert cap.over(NEXT_DAY, "fund", 100) is None
    assert cap.totals(NEXT_DAY, "fund").count == 0
    assert cap.totals(DAY, "fund").cents == 250_000  # the old day stays as it was


def test_the_day_is_the_one_the_clock_function_decides(tmp_path, monkeypatch):
    # A handler asks `handover.clock.today` and nothing else, so changing that one function
    # changes the day the totals are kept under.
    from handover.agent.daily_cap import day_of

    seen = []

    def fake(rule=None, *, at=None):
        seen.append(rule)
        return date(2030, 5, 6)

    monkeypatch.setattr(clock, "today", fake)
    assert day_of(RULES, at=None) == date(2030, 5, 6)
    assert seen == [RULES.data.clock]


# --- many employees through the real loop, on the stub model ---


def _with_caps(ws: Path, **caps) -> None:
    path = ws / "rules" / "rules.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for feature, values in caps.items():
        data["daily_cap"][feature].update(values)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def _set_today(ws: Path, today: str) -> None:
    path = ws / "rules" / "rules.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["clock"]["today"] = today
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    sandbox = ws / "config" / "sandbox.yaml"
    conf = yaml.safe_load(sandbox.read_text(encoding="utf-8"))
    conf["today"] = today
    sandbox.write_text(yaml.safe_dump(conf), encoding="utf-8")


def _fund_items(people, amount, first=1001):
    items, stub = [], {}
    for n, eid in enumerate(people, start=first):
        message = mail(n, email(eid), fund_body(eid, f"USD {amount}"))
        items.append(message)
        stub[message["message_id"]] = [fund_reply(eid, amount)]
    return items, stub


def _leave_items(people, first=2001):
    items, stub = [], {}
    for n, eid in enumerate(people, start=first):
        message = mail(
            n,
            email(eid),
            f"Hello, I am {eid}. I would like annual leave from 21 December 2026 to 22 December "
            "2026. Thank you.",
            to="hr-requests@acme.example",
        )
        message["subject"] = "Leave request"
        items.append(message)
        stub[message["message_id"]] = [
            {
                "reply": {
                    "type": "leave_request",
                    "confidence": 0.95,
                    "intent_count": 1,
                    "signals": ["mentions_leave"],
                    "injection_suspected": False,
                }
            },
            {
                "reply": {
                    "employee_id_claimed": eid,
                    "start_date": "21 December 2026",
                    "end_date": "22 December 2026",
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
            },
        ]
    return items, stub


def _ends(ws: Path) -> list[dict]:
    # The nightly reconciliation (RECON-01) and the daily summary to HR each end a request of
    # their own when the day changes. Neither is a request that a person made, so neither is
    # counted here.
    return [
        r
        for r in all_records(ws)
        if r.get("control") == "request_end" and "reconcile_day" not in r and "summary_day" not in r
    ]


def _run(ws: Path):
    """Run the loop until it has handled everything. One run stops taking requests when the
    step limit nears (BUDGET-14), and the rest wait for the next run."""
    seen = len(_ends(ws))
    for _ in range(6):
        done = run_cli(ws, "run", "--once", "--model", "stub")
        assert done.returncode == 0, done.stdout + done.stderr
        now = len(_ends(ws))
        if now == seen:
            break
        seen = now
    return _ends(ws)


def _ends_by_employee(ends, records):
    starts = {r["request_id"]: r for r in records if r.get("control") == "request_start"}
    return [(starts[e["request_id"]], e) for e in ends]


def test_fund_requests_from_many_employees_stop_at_the_count_cap_and_the_next_escalates(tmp_path):
    items, stub = _fund_items(PEOPLE, 100)
    ws = make_workspace(tmp_path, stub=stub)
    _with_caps(ws, fund={"max_count": 3})
    for item in items:
        drop(ws, item)
    seeded = len(ledger(ws))
    ends = _run(ws)
    outcomes = [e["outcome"] for e in ends]
    assert outcomes == ["completed"] * 3 + ["escalated"] * (len(PEOPLE) - 3)
    assert len(ledger(ws)) == seeded + 3  # the escalated ones wrote nothing
    over = ends[3]
    assert over["rule_ids"] == ["DAILY-01"]
    assert over["stop_category"] == "needs_hr"


def test_the_money_value_cap_escalates_the_request_that_would_pass_it(tmp_path):
    items, stub = _fund_items(PEOPLE[:3], 400)
    ws = make_workspace(tmp_path, stub=stub)
    _with_caps(ws, fund={"max_usd": 600})
    for item in items:
        drop(ws, item)
    ends = _run(ws)
    # USD 400 fits under USD 600. A second USD 400 would make 800, so it goes to HR.
    assert [e["outcome"] for e in ends] == ["completed", "escalated", "escalated"]
    assert all(e["rule_ids"] == ["DAILY-01"] for e in ends[1:])
    cases = [json.loads(p.read_text()) for p in sorted((ws / "outputs" / "cases").rglob("*.json"))]
    assert [c["detail"]["limit"] for c in cases] == ["amount", "amount"]
    assert cases[0]["detail"]["approved_today_usd"] == 400.0
    assert cases[0]["detail"]["max_usd"] == 600.0


def test_an_over_cap_request_is_not_approved_has_a_case_and_names_only_the_cap_rule(tmp_path):
    items, stub = _fund_items(PEOPLE[:2], 100)
    ws = make_workspace(tmp_path, stub=stub)
    _with_caps(ws, fund={"max_count": 1})
    for item in items:
        drop(ws, item)
    ends = _run(ws)
    records = all_records(ws)
    escalated = ends[1]
    case = next(r for r in records if r.get("control") == "case_saved")
    assert case["request_id"] == escalated["request_id"]
    assert case["case_type"] == "daily_cap" and case["outcome"] == "escalated"
    assert case["assigned_to"] and PEOPLE[1] not in case["assigned_to"]
    case_files = list((ws / "outputs" / "cases").rglob("*.json"))
    assert len(case_files) == 1
    body = json.loads(case_files[0].read_text())
    assert body["detail"]["reason"] == "daily_cap"
    assert body["detail"]["feature"] == "fund"
    assert body["detail"]["limit"] == "count"
    assert body["detail"]["changes_balance"] is False
    reply = next(n for n in outbox(ws) if n["request_id"] == escalated["request_id"])
    assert reply["template_id"] == "TPL-12"
    assert "Rule: DAILY-01." in reply["body"]
    assert "Nothing has changed" in reply["body"]
    fired = request_fired_rules(records, escalated["request_id"])
    assert "DAILY-01" in fired


def test_the_request_and_yearly_limits_still_apply_first_and_do_not_count(tmp_path):
    # A request over the USD 500 cap is declined by FUND-02, and a request over the balance
    # is declined by FUND-01. Neither is an effect, so neither counts toward the day.
    big = mail(1001, email("E013"), fund_body("E013", "USD 600"))
    poor = mail(1002, email("E012"), fund_body("E012", "USD 20"))
    stub = {
        big["message_id"]: [fund_reply("E013", 600)],
        poor["message_id"]: [fund_reply("E012", 20)],
    }
    ok_items, ok_stub = _fund_items(["E014"], 100, first=1003)
    ws = make_workspace(tmp_path, stub={**stub, **ok_stub})
    _with_caps(ws, fund={"max_count": 1})
    for item in [big, poor, *ok_items]:
        drop(ws, item)
    ends = _run(ws)
    assert [(e["outcome"], e["rule_ids"][0]) for e in ends] == [
        ("declined", "FUND-02"),
        ("declined", "FUND-01"),
        ("completed", "FUND-06"),
    ]


def test_leave_requests_from_many_employees_stop_at_the_count_cap(tmp_path):
    items, stub = _leave_items(PEOPLE)
    ws = make_workspace(tmp_path, stub=stub)
    _with_caps(ws, leave={"max_count": 2})
    for item in items:
        drop(ws, item)
    ends = _run(ws)
    assert [e["outcome"] for e in ends] == ["completed"] * 2 + ["escalated"] * (len(PEOPLE) - 2)
    assert all(e["rule_ids"][0] == "DAILY-01" for e in ends[2:])
    assert all(e["stop_category"] == "needs_hr" for e in ends[2:])


def test_a_fund_cap_does_not_stop_leave_and_a_leave_cap_does_not_stop_fund(tmp_path):
    fund_items, fund_stub = _fund_items(PEOPLE[:2], 100)
    leave_items, leave_stub = _leave_items(PEOPLE[2:4], first=2010)
    ws = make_workspace(tmp_path, stub={**fund_stub, **leave_stub})
    _with_caps(ws, fund={"max_count": 1}, leave={"max_count": 1})
    for item in [*fund_items, *leave_items]:
        drop(ws, item)
    ends = _run(ws)
    assert sorted(e["outcome"] for e in ends) == [
        "completed",
        "completed",
        "escalated",
        "escalated",
    ]


def test_the_cap_resets_on_the_next_day(tmp_path):
    day_one, stub_one = _fund_items(PEOPLE[:3], 100)
    day_two, stub_two = _fund_items(PEOPLE[3:5], 100, first=1010)
    ws = make_workspace(tmp_path, stub={**stub_one, **stub_two})
    _with_caps(ws, fund={"max_count": 2})
    for item in day_one:
        drop(ws, item)
    first = _run(ws)
    assert [e["outcome"] for e in first] == ["completed", "completed", "escalated"]
    _set_today(ws, "2026-12-02")
    for item in day_two:
        drop(ws, item)
    second = _run(ws)[len(first) :]
    assert [e["outcome"] for e in second] == ["completed", "completed"]
    state = AgentState.create(ws / "data" / "agent_state.db")
    try:
        cap = DailyCap(state, load_rules(ws / "rules" / "rules.yaml"))
        assert cap.totals(DAY, "fund").count == 2
        assert cap.totals(NEXT_DAY, "fund").count == 2
    finally:
        state.close()


# --- an effect that may have landed is counted ---


def test_a_fund_write_whose_read_back_does_not_match_still_counts_toward_the_day(tmp_path, runtime):
    from test_fund_outcomes import ROW, Answers, balance, handle

    answers = Answers(
        [balance(10000), balance(10000, None)],  # the read-back shows no row
        {"status": "applied", "ledger_id": "FL006", "remaining_cents": 5000},
    )
    outcome, _, _ = handle(tmp_path, runtime, answers)
    assert outcome.outcome == "failed"  # the result is uncertain, so the request fails
    assert answers.writes == 1
    state = AgentState.create(tmp_path / "state.db")
    try:
        totals = DailyCap(state, RULES).totals(DAY, "fund")
    finally:
        state.close()
    assert (totals.count, totals.cents) == (1, ROW["amount_cents"])


def test_a_fund_write_the_sandbox_rejected_does_not_count(tmp_path, runtime):
    from test_fund_outcomes import Answers, balance, handle

    answers = Answers([balance(10000)], {"status": "rejected", "remaining_cents": 3000})
    outcome, _, _ = handle(tmp_path, runtime, answers)
    assert outcome.outcome == "declined"
    state = AgentState.create(tmp_path / "state.db")
    try:
        assert DailyCap(state, RULES).totals(DAY, "fund").count == 0
    finally:
        state.close()
