"""The seed check per feature (decision 31): after a scenario runs through
`hr-steward run --once`, the read model returns what its portal page must show.

Each scenario runs in its own workspace as a real process with the stub model. Happy
results: S-FUND-01, S-LEAVE-01, S-INFO-03, S-REPORT-01, S-MEET-01. Unhappy results:
S-FUND-03, S-LEAVE-02, S-MEET-02.
"""

import pytest

from hr_steward.portal import cases, fund, leave, meetings, members, reports, requests
from hr_steward.portal.viewer import viewer_for
from hr_steward.portal.workspace import Workspace

from support.portal import run_all, scenario_workspace

SCENARIOS = (
    "S-FUND-01",
    "S-FUND-03",
    "S-LEAVE-01",
    "S-LEAVE-02",
    "S-INFO-03",
    "S-REPORT-01",
    "S-MEET-01",
    "S-MEET-02",
)


@pytest.fixture(scope="module")
def spaces(tmp_path_factory):
    roots = {}
    for scenario_id in SCENARIOS:
        root = tmp_path_factory.mktemp(scenario_id.lower())
        roots[scenario_id] = scenario_workspace(root, [scenario_id])
    run_all(list(roots.values()))
    return {scenario_id: Workspace.at(root) for scenario_id, root in roots.items()}


def hr(ws):
    return viewer_for(ws, "E021")


# --- fund requests ---


def test_s_fund_01_shows_approved_with_the_ledger_entry_and_the_new_balance(spaces):
    ws = spaces["S-FUND-01"]
    page = fund.fund_page(ws, hr(ws), employee="E011")
    assert page["tiles"]["yearly_limit_usd"] == 1000
    assert page["tiles"]["cap_per_request_usd"] == 500
    assert page["tiles"]["remaining_usd"] == 50.0
    [request] = page["requests"]
    assert (request["status"], request["status_label"], request["chip"]) == (
        "approved",
        "Approved",
        "green",
    )
    [entry] = [e for e in page["ledger"] if e["request_id"] == request["request_id"]]
    assert entry["amount_usd"] == 50.0
    assert entry["balance_after_usd"] == 50.0
    assert entry["trace"]["href"] == f"/api/portal/requests/{request['request_id']}/trace"


def test_s_fund_03_shows_rejected_with_its_rule(spaces):
    ws = spaces["S-FUND-03"]
    page = fund.fund_page(ws, hr(ws), employee="E011")
    [request] = page["requests"]
    assert (request["status_label"], request["chip"]) == ("Rejected", "red")
    assert request["rule_id"] == "FUND-01"
    assert not [e for e in page["ledger"] if e["request_id"] == request["request_id"]]


# --- leave applications ---


def test_s_leave_01_shows_the_calendar_with_the_counted_days(spaces):
    ws = spaces["S-LEAVE-01"]
    page = leave.leave_page(ws, hr(ws), employee="E006", month="2026-12")
    counted = ["2026-12-23", "2026-12-24", "2026-12-28", "2026-12-29", "2026-12-30"]
    [application] = [a for a in page["applications"] if a["request_id"]]
    assert application["status_label"] == "Approved"
    assert application["counted_days"] == counted
    assert application["working_days"] == 5
    days = {d["date"]: d for d in page["calendar"]["days"]}
    for day in counted:
        assert [x["employee_id"] for x in days[day]["leave"]] == ["E006"]
    assert days["2026-12-25"]["holiday"] == "Year-end holiday"
    assert days["2026-12-25"]["leave"] == []
    assert days["2026-12-26"]["weekend"] and days["2026-12-27"]["weekend"]
    assert page["balances"]["E006"]["annual"] == 0


def test_s_leave_02_shows_in_discussion_with_the_case_and_its_options(spaces):
    ws = spaces["S-LEAVE-02"]
    page = leave.leave_page(ws, hr(ws), employee="E007", month="2026-12")
    [application] = [a for a in page["applications"] if a["request_id"]]
    assert (application["status_label"], application["chip"]) == ("In discussion", "blue")
    case = application["case"]
    assert case["case_type"] == "leave_shortfall"
    assert case["status_label"] == "In discussion"
    assert case["assigned_to"] == [{"employee_id": "E022", "label": "HR Y"}]
    assert case["options"] == [
        "take_remaining_days_only",
        "take_unpaid_leave_for_shortfall",
        "employer_considers_emergency_or_health_reason",
    ]
    assert page["balances"]["E007"]["annual"] == 3, "a shortfall changes no balance"
    [card] = cases.cases_page(ws, hr(ws))["cases"]
    assert card["case_id"] == case["case_id"]
    assert card["request_id"] == application["request_id"]


# --- personal information updates ---


def test_s_info_03_shows_the_change_history_with_the_held_badge(spaces):
    ws = spaces["S-INFO-03"]
    profile = members.profile(ws, hr(ws), "E014")
    held = [h for h in profile["history"] if h["held"]]
    changed = [h for h in profile["history"] if not h["held"]]
    assert [(h["field"], h["reason"]) for h in held] == [("mobile_number", "held")]
    assert [h["field"] for h in changed] == ["address"]
    assert changed[0]["request_id"] == held[0]["request_id"]
    [request] = requests.list_requests(ws, hr(ws), type="info_update")
    assert request["status_label"] == "Partly updated"
    assert request["held_fields"] == ["mobile_number"]


# --- monthly report ---


def test_s_report_01_shows_the_opened_report(spaces):
    ws = spaces["S-REPORT-01"]
    [row] = reports.reports_list(ws, hr(ws))["reports"]
    assert (row["month"], row["status_label"], row["trigger"]) == ("2026-11", "Ready", "button")
    report = reports.open_report(ws, hr(ws), "2026-11")
    assert report["tiles"]["headcount"] == 25
    assert report["tiles"]["unapproved_absence"] == 1
    assert len(report["employees"]) == 25
    assert {(r["employee_id"], r["class"]) for r in report["review"]} >= {
        ("E018", "unapproved_absence"),
        ("E019", "data_gap"),
    }
    assert any(line.startswith("Run ID:") for line in report["footer"])
    md = reports.report_download(ws, hr(ws), "2026-11", "md")
    csv = reports.report_download(ws, hr(ws), "2026-11", "csv")
    assert md["filename"].endswith(".md") and "## Footer" in md["text"]
    assert csv["filename"].endswith(".csv") and "E018" in csv["text"]


# --- meetings ---


def test_s_meet_01_shows_the_proposal_with_its_slots(spaces):
    ws = spaces["S-MEET-01"]
    page = meetings.meetings_page(ws, hr(ws))
    [proposal] = page["proposals"]
    assert proposal["status_label"] == "Waiting for HR to confirm"
    assert proposal["team"] == "Data"
    assert len(proposal["slots"]) == 3
    assert all(s["start"] < s["end"] for s in proposal["slots"])
    assert proposal["case"] is None


def test_s_meet_02_shows_the_no_slot_case(spaces):
    ws = spaces["S-MEET-02"]
    [proposal] = meetings.meetings_page(ws, hr(ws))["proposals"]
    assert proposal["status"] == "no_slot"
    assert proposal["slots"] == []
    case = proposal["case"]
    assert case["case_type"] == "meeting_no_slot"
    assert case["status_label"] == "In discussion"
    assert case["options"] == ["widen_window", "shorten_meeting", "exclude_member"]
    assert case["assigned_to"] == [{"employee_id": "E022", "label": "HR Y"}]


# --- requests: route chip, confidence, timeline and trace link ---


def test_requests_carry_the_route_chip_and_the_confidence(spaces):
    ws = spaces["S-LEAVE-01"]
    [request] = requests.list_requests(ws, hr(ws))
    assert request["route"] == "leave_request"
    assert request["confidence"] == 0.95
    assert request["decided_by"] == "model"
    channel = requests.list_requests(spaces["S-FUND-01"], hr(spaces["S-FUND-01"]))[0]
    assert (channel["decided_by"], channel["confidence"]) == ("channel", None)


def test_one_request_has_its_status_timeline_and_its_trace_link(spaces):
    ws = spaces["S-LEAVE-02"]
    [summary] = requests.list_requests(ws, hr(ws))
    detail = requests.get_request(ws, hr(ws), summary["request_id"])
    assert [e["label"] for e in detail["timeline"]] == ["In progress", "In discussion"]
    last = detail["timeline"][-1]
    assert last["rule_id"] == "LEAVE-03"
    assert last["assigned_to"] == ["E022"]
    assert last["case_id"]
    assert detail["trace"]["run_id"].startswith("run-")
    records = requests.request_trace(ws, hr(ws), summary["request_id"])["records"]
    assert records and all(r["request_id"] == summary["request_id"] for r in records)
