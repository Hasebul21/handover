"""The meeting's scope hooks: every call is checked, whoever proposed it.

- MEET-09: leave-record and calendar reads only for the members this request's own team
  call returned. A calendar read before any team call is denied.
- MEET-01: those reads stay inside the window HR gave.
- MEET-07: `book_event` only for the proposal HR confirmed in this request: the same key,
  members, start and end. A booking with no confirmed proposal is denied.
"""

from hr_steward.agent.scope import RequestScope
from hr_steward.runtime.hooks import SKIP, CallContext

REQ = "req-20261201-0002"
TEAM = ["E011", "E012", "E013"]
WINDOW = {"start": "2026-12-07", "end": "2026-12-11"}
BOOKING = {
    "booking_key": "prop-20261201-0001:s1",
    "members": ["E011", "E012"],
    "start_at": "2026-12-09T14:30:00+06:00",
    "end_at": "2026-12-09T15:30:00+06:00",
    "request_id": REQ,
}


def ctx(name, args, request_id=REQ):
    return CallContext(
        kind="tool",
        name=name,
        args=args,
        effect=None,
        request_id=request_id,
        feature="meet",
        route="meeting_request",
        step=1,
    )


def check(scope, name, args, request_id=REQ):
    """The first hook that denies: its rule and its answer. None when all pass."""
    for hook in scope.hooks():
        answer = hook.check(ctx(name, args, request_id))
        if answer is not SKIP and answer is not None:
            return hook.rule_id, answer
    return None


def granted():
    scope = RequestScope()
    scope.grant_meeting(REQ, TEAM, "2026-12-07", "2026-12-11")
    return scope


def test_reads_for_the_team_inside_the_window_pass():
    scope = granted()
    assert check(scope, "read_calendar", {"employee_id": "E011", **WINDOW}) is None
    leave = {"employee_ids": TEAM, **WINDOW, "status": "approved"}
    assert check(scope, "get_leave_records", leave) is None


def test_a_calendar_read_for_someone_outside_the_team_is_denied():
    assert check(granted(), "read_calendar", {"employee_id": "E001", **WINDOW})[0] == "MEET-09"


def test_a_leave_read_naming_someone_outside_the_team_is_denied():
    args = {"employee_ids": ["E011", "E001"], **WINDOW}
    assert check(granted(), "get_leave_records", args)[0] == "MEET-09"


def test_a_calendar_read_before_any_team_call_is_denied():
    assert check(RequestScope(), "read_calendar", {"employee_id": "E011", **WINDOW})[0] == "MEET-09"


def test_a_read_outside_the_window_is_denied():
    args = {"employee_id": "E011", "start": "2026-12-01", "end": "2026-12-11"}
    assert check(granted(), "read_calendar", args)[0] == "MEET-01"


def test_another_request_does_not_get_this_request_s_grant():
    args = {"employee_id": "E011", **WINDOW}
    assert check(granted(), "read_calendar", args, request_id="req-20261201-0009")[0] == "MEET-09"


def test_a_booking_with_no_confirmed_proposal_is_denied():
    assert check(granted(), "book_event", BOOKING)[0] == "MEET-07"


def test_the_booking_hr_confirmed_passes():
    scope = granted()
    scope.grant_booking(
        REQ, **{k: BOOKING[k] for k in ("booking_key", "members", "start_at", "end_at")}
    )
    assert check(scope, "book_event", BOOKING) is None


def test_a_booking_that_differs_from_the_confirmed_one_is_denied():
    scope = granted()
    scope.grant_booking(
        REQ, **{k: BOOKING[k] for k in ("booking_key", "members", "start_at", "end_at")}
    )
    for change in (
        {"members": ["E011", "E012", "E001"]},
        {"start_at": "2026-12-09T09:00:00+06:00"},
        {"end_at": "2026-12-09T17:00:00+06:00"},
        {"booking_key": "prop-20261201-0002:s1"},
        {"request_id": "req-20261201-0009"},
    ):
        assert check(scope, "book_event", {**BOOKING, **change})[0] == "MEET-07", change


def test_a_report_grant_does_not_open_meeting_reads_and_the_reverse():
    scope = RequestScope()
    scope.grant_report(REQ, "2026-11", "2026-11-01", "2026-11-30", ["E011"])
    assert check(scope, "read_calendar", {"employee_id": "E011", **WINDOW})[0] == "MEET-09"
    meeting = granted()
    args = {"employee_ids": TEAM, **WINDOW}
    assert check(meeting, "get_leave_records", args) is None  # REPORT-03 skips a meeting read


def test_closing_the_request_drops_its_grants():
    scope = granted()
    scope.close(REQ)
    assert check(scope, "read_calendar", {"employee_id": "E011", **WINDOW})[0] == "MEET-09"
