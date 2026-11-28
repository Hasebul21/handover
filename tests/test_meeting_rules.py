"""What the meeting feature adds to the rules file (Step 9).

- The `meeting_request` allowlist gains the HR user's record (`find_employee`) for the
  reply address, and the read-backs of a notice and a case (`read_message`, `read_case`).
- Two fixed times: a chat follow-up expires after `meetings.followup_expiry_minutes`
  (MEET-01), and an unconfirmed proposal after `meetings.confirmation_expiry_minutes`
  (MEET-07).
- TPL-16 tells HR and each attendee that the meeting is booked, with the time zone.
- TPL-07 can ask for a meeting length that fits a working day.
"""

import pytest
import yaml

from hr_steward.agent.templates import SUBJECTS, render
from hr_steward.policy import contract
from hr_steward.policy.rules import RulesError, load_rules

from support.workspace import REPO

SHIPPED = REPO / "rules" / "rules.yaml"
RULES = load_rules(SHIPPED)


def problems_after(tmp_path, change):
    data = yaml.safe_load(SHIPPED.read_text())
    change(data)
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    with pytest.raises(RulesError) as caught:
        load_rules(path)
    return caught.value.problems


def test_the_meeting_allowlist_has_the_reply_and_read_back_tools():
    tools = set(RULES.data.feature_tool_allowlists["meeting_request"])
    assert {"find_employee", "read_message", "read_case"} <= tools
    assert {"find_team_members", "get_leave_records", "read_calendar", "find_common_slot"} <= tools
    assert {"book_event", "get_event", "save_case", "send_message"} <= tools
    assert not tools & {"list_employees", "read_attendance", "update_employee_fields"}


def test_the_follow_up_and_the_confirmation_expire_after_fixed_times():
    meetings = RULES.data.meetings
    assert meetings.followup_expiry_minutes == 30
    assert meetings.confirmation_expiry_minutes == 60


def test_an_expiry_of_zero_minutes_is_refused(tmp_path):
    problems = problems_after(tmp_path, lambda d: d["meetings"].update(followup_expiry_minutes=0))
    assert any("followup_expiry_minutes" in p for p in problems)


def test_the_booked_notice_names_the_slot_the_time_zone_and_the_event():
    assert "TPL-16" in contract.TEMPLATE_IDS
    assert SUBJECTS["TPL-16"] == "Meeting booked"
    out = render(
        "TPL-16",
        {
            "first_name": "Hugo",
            "team": "Payments",
            "slot_list": ["Wednesday 9 December 2026 at 14:30 to 15:30"],
            "duration_minutes": 60,
            "attendee_count": 5,
            "event_ref": "ev-0001",
            "request_ref": "req-20261201-0002",
        },
        RULES,
    )
    assert out.body == (
        "Hello Hugo. A 60-minute meeting for team Payments is booked on Wednesday 9 December "
        "2026 at 14:30 to 15:30, Asia/Dhaka time. Attendees invited: 5. Event: ev-0001. "
        "Reference: req-20261201-0002. Rule: MEET-08."
    )


def test_tpl_07_can_ask_for_a_meeting_length():
    out = render(
        "TPL-07",
        {
            "first_name": "Hugo",
            "need": "duration",
            "request_ref": "req-20261201-0001",
            "rule_id": "MEET-06",
        },
        RULES,
    )
    assert "a meeting length from 5 minutes to 8 hours" in out.body
