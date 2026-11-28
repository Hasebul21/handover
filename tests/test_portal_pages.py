"""One read-model function per navbar page (decisions 30 and 31), on one workspace where
five scenarios ran through `hr-steward run --once`: S-FUND-01 (E011), S-LEAVE-01 (E006),
S-LEAVE-02 (E007), S-INFO-03 (E014) and S-MEET-04 (Platform, with flags)."""

import json
from datetime import date, datetime

import pytest

from hr_steward.agent.meeting_store import MeetingStore
from hr_steward.portal import (
    attendance,
    cases,
    chat,
    dashboard,
    events,
    fund,
    leave,
    meetings,
    members,
    reports,
    requests,
    safety,
)
from hr_steward.portal.viewer import Forbidden, NotFound, viewer_for
from hr_steward.portal.workspace import Workspace
from hr_steward.state import AgentState

from support.portal import run_all, scenario_workspace

MIXED = ("S-FUND-01", "S-LEAVE-01", "S-LEAVE-02", "S-INFO-03", "S-MEET-04")


@pytest.fixture(scope="module")
def ws(tmp_path_factory):
    root = scenario_workspace(tmp_path_factory.mktemp("mixed"), list(MIXED))
    run_all([root])
    return Workspace.at(root)


@pytest.fixture
def hr(ws):
    return viewer_for(ws, "E021")


@pytest.fixture
def e006(ws):
    return viewer_for(ws, "E006")


def test_the_viewer_comes_from_the_rules_hr_list(ws):
    assert viewer_for(ws, "E022").is_hr and viewer_for(ws, "E022").label == "HR Y"
    assert not viewer_for(ws, "E006").is_hr
    with pytest.raises(NotFound):
        viewer_for(ws, "E099")


# --- Dashboard ---


def test_dashboard_counts_by_status(ws, hr, e006):
    page = dashboard.dashboard_page(ws, hr)
    assert page["by_status"] == {
        "approved": 2,
        "in_discussion": 1,
        "partly_updated": 1,
        "waiting_for_hr": 1,
    }
    assert page["total"] == 5
    assert page["open_cases"] == 1
    assert dashboard.dashboard_page(ws, e006)["by_status"] == {"approved": 1}


# --- Requests ---


def test_requests_filter_by_employee_type_and_status(ws, hr):
    assert [r["employee_id"] for r in requests.list_requests(ws, hr, employee="E006")] == ["E006"]
    assert len(requests.list_requests(ws, hr, type="leave_request")) == 2
    approved = requests.list_requests(ws, hr, status="approved")
    assert sorted(r["route"] for r in approved) == ["fund_request", "leave_request"]
    assert (
        requests.list_requests(ws, hr, type="leave_request", status="approved")[0]["employee_id"]
        == "E006"
    )


def test_an_employee_sees_only_their_own_requests(ws, e006):
    rows = requests.list_requests(ws, e006)
    assert [r["employee_id"] for r in rows] == ["E006"]
    with pytest.raises(Forbidden):
        requests.list_requests(ws, e006, employee="E007")
    other = requests.list_requests(ws, viewer_for(ws, "E021"), employee="E007")[0]
    with pytest.raises(NotFound):
        requests.get_request(ws, e006, other["request_id"])
    with pytest.raises(NotFound):
        requests.request_trace(ws, e006, other["request_id"])


# --- Leave ---


def test_leave_balances_and_records_per_employee(ws, hr):
    page = leave.leave_page(ws, hr, employee="E016", month="2026-12")
    assert page["balances"] == {"E016": {"annual": 20, "sick": 10}}
    [seeded] = page["applications"]
    assert (seeded["start_date"], seeded["status_label"], seeded["request_id"]) == (
        "2026-12-08",
        "Approved",
        None,
    )
    everyone = leave.leave_page(ws, hr, month="2026-12")
    assert len(everyone["balances"]) == 25
    day = {d["date"]: d for d in everyone["calendar"]["days"]}["2026-12-15"]
    assert [x["employee_id"] for x in day["leave"]] == ["E017"]


def test_an_employee_sees_only_their_own_leave(ws, e006):
    page = leave.leave_page(ws, e006, month="2026-12")
    assert list(page["balances"]) == ["E006"]
    for day in page["calendar"]["days"]:
        assert all(x["employee_id"] == "E006" for x in day["leave"])
    with pytest.raises(Forbidden):
        leave.leave_page(ws, e006, employee="E007")


# --- Attendance and Remote work ---


def test_attendance_per_employee_and_month(ws, hr):
    page = attendance.attendance_page(ws, hr, employee="E006", month="2026-11")
    fridays = [r for r in page["rows"] if date.fromisoformat(r["date"]).weekday() == 4]
    assert fridays and all(r["work_mode"] == "remote" for r in fridays)
    assert all("note" not in r for r in page["rows"])
    summary = page["summary"]
    assert summary["remote_days"] == len(fridays)
    assert summary["present_days"] == summary["office_days"] + summary["remote_days"]
    assert summary["working_days"] == 20  # November 2026 less Foundation Day
    gaps = attendance.attendance_page(ws, hr, employee="E019", month="2026-11")["summary"]
    assert gaps["missing_days"] == ["2026-11-09", "2026-11-10"]


def test_attendance_for_everyone_is_hr_only(ws, hr, e006):
    page = attendance.attendance_page(ws, hr, month="2026-11")
    assert len(page["employees"]) == 25
    assert attendance.attendance_page(ws, e006, month="2026-11")["employee_id"] == "E006"
    with pytest.raises(Forbidden):
        attendance.attendance_page(ws, e006, employee="E011", month="2026-11")


def test_remote_work_days(ws, hr, e006):
    page = remote_work = attendance.remote_work_page(ws, hr, month="2026-11")
    by_id = {e["employee_id"]: e for e in page["employees"]}
    assert set(by_id) == {"E006", "E007", "E008", "E009", "E010"}
    assert by_id["E006"]["days"] == ["2026-11-06", "2026-11-13", "2026-11-20", "2026-11-27"]
    assert "2026-11-27" not in by_id["E009"]["days"], "E009 left on 20 Nov"
    mine = attendance.remote_work_page(ws, e006, month="2026-11")
    assert [e["employee_id"] for e in mine["employees"]] == ["E006"]
    assert remote_work["month"] == "2026-11"


# --- Members ---


def test_member_directory_masks_the_mobile_number(ws, hr):
    page = members.directory(ws, hr)
    assert len(page["members"]) == 25
    row = {m["employee_id"]: m for m in page["members"]}["E013"]
    assert set(row) >= {"name", "team", "role", "official_email", "mobile_masked"}
    assert row["official_email"].endswith("@acme.example")
    assert row["mobile_masked"].endswith("13") and "1000" not in row["mobile_masked"]
    assert [m["employee_id"] for m in members.directory(ws, hr, q="E014")["members"]] == ["E014"]
    platform = members.directory(ws, hr, team="T2")["members"]
    assert [m["employee_id"] for m in platform] == ["E006", "E007", "E008", "E009", "E010"]


def test_a_profile_is_for_the_employee_or_hr(ws, e006):
    assert members.profile(ws, e006, "E006")["employee_id"] == "E006"
    with pytest.raises(Forbidden):
        members.profile(ws, e006, "E014")


# --- Fund ---


def test_fund_balances_and_every_ledger_entry_for_hr(ws, hr, e006):
    page = fund.fund_page(ws, hr)
    assert page["tiles"]["remaining_usd"] is None
    assert len(page["ledger"]) == 6  # five seeded entries and S-FUND-01
    mine = fund.fund_page(ws, e006)
    assert mine["tiles"]["remaining_usd"] == 1000.0 and mine["ledger"] == []
    with pytest.raises(Forbidden):
        fund.fund_page(ws, e006, employee="E011")


# --- Meetings ---


def test_meeting_flags_for_a_departed_member_and_no_calendar(ws, hr):
    [proposal] = meetings.meetings_page(ws, hr)["proposals"]
    kinds = {(f["employee_id"], f["kind"]) for f in proposal["flags"]}
    assert ("E009", "departed") in kinds
    assert ("E010", "no_calendar") in kinds


def test_the_week_calendar_shows_booked_meetings(tmp_path):
    root = scenario_workspace(tmp_path, [])
    state = AgentState.create(root / "data" / "agent_state.db")
    MeetingStore(state).save_event(
        event_id="EV-0001",
        proposal_id="prop-20261201-0001",
        request_id="req-20261201-0002",
        team_id="T3",
        start="2026-12-09T14:30:00+06:00",
        end="2026-12-09T15:30:00+06:00",
        attendees=["E011", "E012"],
        status="booked",
        created_at=datetime.fromisoformat("2026-12-01T10:20:00+06:00"),
    )
    state.close()
    ws = Workspace.at(root)
    page = meetings.meetings_page(ws, viewer_for(ws, "E021"), week="2026-12-09")
    assert page["week"]["start"] == "2026-12-07"
    days = {d["date"]: d for d in page["week"]["days"]}
    assert list(days) == ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"]
    [event] = days["2026-12-09"]["events"]
    assert event["attendees"] == ["E011", "E012"] and event["team"] == "Payments"
    assert meetings.meetings_page(ws, viewer_for(ws, "E011"))["events"][0]["event_id"] == "EV-0001"
    assert meetings.meetings_page(ws, viewer_for(ws, "E016"))["events"] == []


# --- Cases ---


def test_case_cards_with_owner_and_status(ws, hr, e006):
    [card] = cases.cases_page(ws, hr)["cases"]
    assert card["requester"] == "E007"
    assert card["assigned_to"] == [{"employee_id": "E022", "label": "HR Y"}]
    assert card["status_label"] == "In discussion"
    assert card["request"]["href"] == f"/api/portal/requests/{card['request_id']}"
    assert cases.cases_page(ws, e006)["cases"] == []
    assert len(cases.cases_page(ws, viewer_for(ws, "E007"))["cases"]) == 1


# --- Reports, Safety and Chatbot: HR pages ---


def test_hr_pages_refuse_an_employee(ws, e006):
    for page in (
        lambda: reports.reports_list(ws, e006),
        lambda: reports.open_report(ws, e006, "2026-11"),
        lambda: reports.report_download(ws, e006, "2026-11", "csv"),
        lambda: reports.report_progress(ws, e006),
        lambda: safety.safety_page(ws, e006),
        lambda: chat.chat_page(ws, e006),
    ):
        with pytest.raises(Forbidden):
            page()


def test_reports_list_is_empty_before_a_report(ws, hr):
    assert reports.reports_list(ws, hr)["reports"] == []
    assert reports.report_progress(ws, hr)["running"] is None
    with pytest.raises(NotFound):
        reports.open_report(ws, hr, "2026-11")


def test_safety_page_shows_switches_and_runs(ws, hr):
    (ws.traces / "switches.json").write_text(
        json.dumps({"paused_features": {"fund": "2026-11-28T10:00:00.000Z"}, "tools_off": {}})
    )
    try:
        page = safety.safety_page(ws, hr)
    finally:
        (ws.traces / "switches.json").unlink()
    assert page["switches"]["paused_features"] == ["fund"]
    assert page["switches"]["tools_off"] == []
    [run] = page["runs"]
    assert run["outcome"] == "completed"
    assert run["requests_by_outcome"]["escalated"] == 1


def test_chat_page_shows_the_session_and_its_reply(ws, hr):
    [session] = chat.chat_page(ws, hr)["sessions"]
    [turn] = session["turns"]
    assert turn["status_label"] == "Waiting for HR to confirm"
    assert turn["replies"] and turn["replies"][0]["template_id"]


# --- Freshness ---


def test_events_since_an_event_number(ws, hr, e006):
    page = events.events_since(ws, hr, after=0)
    assert len(page["events"]) == 10  # In progress and a final status for 5 requests
    numbers = [e["number"] for e in page["events"]]
    assert numbers == sorted(numbers) and page["last"] == numbers[-1]
    assert events.events_since(ws, hr, after=page["last"])["events"] == []
    mine = events.events_since(ws, e006, after=0)["events"]
    assert [e["label"] for e in mine] == ["In progress", "Approved"]
