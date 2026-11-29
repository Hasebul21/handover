"""Rule cases for the meeting rules, MEET-01 to MEET-09.

Each rule has one case that must fire and one that must stay quiet. A case calls the code
that decides the rule and returns the rule ID that decided, or `NONE`.

How each rule is reached:

- MEET-01 and MEET-09 are decided in the meeting handler, which needs the sandbox. Their
  cases run a whole request on the scripted stub model (`request`).
- MEET-02, MEET-03, MEET-04, MEET-05, MEET-06 and MEET-08 call the pure function that owns
  the rule (`function`).
- MEET-07 calls the scope hook that denies a booking nobody confirmed (`hook`).
"""

import asyncio
from datetime import date, datetime, time
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

from handover.agent.meeting import _absent, _busy, _unknown
from handover.agent.scope import RequestScope
from handover.evals.rule_cases import NONE, fires, harness, quiet
from handover.meeting.slots import Hours, Slot, find_slots, slot_is_free
from handover.policy.arith import WEEKDAYS
from handover.policy.rules import load_rules
from handover.runtime.hooks import SKIP, CallContext
from handover.runtime.sandbox_client import SandboxClient

RULES = load_rules(harness.REPO / "rules" / "rules.yaml")
SETTINGS = RULES.data.meetings
CALENDAR = RULES.data.calendar
ZONE = ZoneInfo(RULES.data.company.time_zone)
HOURS = Hours(
    time.fromisoformat(CALENDAR.working_hours.start),
    time.fromisoformat(CALENDAR.working_hours.end),
    ZONE,
)
WEEKEND = {WEEKDAYS.index(day) for day in CALENDAR.weekend}
HOLIDAYS = {date.fromisoformat(h.date) for h in CALENDAR.holidays}

MONDAY = date(2026, 12, 7)
TUESDAY = date(2026, 12, 8)
SATURDAY = date(2026, 12, 12)


def at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), ZONE)


def search(days: list[date], *, busy=None, absent=None, buffer_minutes: int | None = None):
    """The slot search with the shipped hours, step and limit."""
    members = sorted({*(busy or {}), *(absent or {}), "E001"})
    return find_slots(
        days=days,
        members=members,
        busy=busy or {},
        absent=absent or {},
        duration_minutes=45,
        hours=HOURS,
        buffer_minutes=SETTINGS.buffer_minutes if buffer_minutes is None else buffer_minutes,
        step_minutes=SETTINGS.slot_step_minutes,
        limit=SETTINGS.max_slots_proposed,
    )


# --- requests on the scripted stub model ---


def payments_request(*, team: str | None = None, window: bool = True) -> dict[str, Any]:
    """A copy of the Payments request row (HR asks in the chat), with one thing changed."""
    row = harness.scenario("S-MEET-03")
    reply = next(iter(row["stub"].values()))[1]["reply"]
    changes: dict[str, Any] = {}
    if team is not None:
        changes["team_name"] = team
    if not window:
        changes.update(window_start=None, window_end=None)
    reply.update(changes)
    when = " from 7 December to 11 December" if window else ""
    row["chat"][0]["text"] = (
        f"Please arrange a 60-minute meeting with the {team or 'Payments'} team{when}."
    )
    for name, value in changes.items():
        reply["null_reasons"][name] = None if value is not None else "not_stated"
    row["id"] = "S-MEET-03-case"
    return row


# --- MEET-01: the window is required ---


@fires("MEET-01", via="request")
def meet_01_no_window_asks_for_the_window() -> str:
    # HR names the team and the length but gives no window: no read happens, HR is asked.
    return harness.request_decision(payments_request(window=False))


@quiet("MEET-01", via="request", expect="MEET-07")
def meet_01_a_given_window_goes_on_to_a_proposal() -> str:
    # The same request with its window: slots are proposed and wait for HR's confirm.
    return harness.request_decision(payments_request())


# --- MEET-02: approved leave records say who is away ---


def away_days(status: str) -> dict[str, set[date]]:
    record = {
        "employee_id": "E012",
        "status": status,
        "start_date": "2026-12-08",
        "end_date": "2026-12-09",
    }
    return _absent([record], ["E011", "E012"], MONDAY, date(2026, 12, 11), {})


@fires("MEET-02", via="function")
def meet_02_approved_leave_makes_a_member_absent() -> str:
    return "MEET-02" if away_days("approved") else NONE


@quiet("MEET-02", via="function")
def meet_02_leave_not_yet_approved_does_not() -> str:
    return "MEET-02" if away_days("pending") else NONE


# --- MEET-03: a slot only on a day when every member is present ---


def absence_removes_a_day(absent_day: date) -> str:
    """MEET-03 decides when a member's absence takes a day away that had a slot."""
    days = [MONDAY, TUESDAY]
    away = search(days, absent={"E002": {absent_day}})
    present = search(days)
    away_days_with_slots = {s.start.date() for s in away.slots}
    all_days_with_slots = {s.start.date() for s in present.slots}
    return "MEET-03" if all_days_with_slots - away_days_with_slots else NONE


@fires("MEET-03", via="function")
def meet_03_a_day_with_an_absent_member_has_no_slot() -> str:
    return absence_removes_a_day(MONDAY)


@quiet("MEET-03", via="function")
def meet_03_leave_outside_the_window_removes_no_day() -> str:
    return absence_removes_a_day(SATURDAY)


# --- MEET-04: the calendar gives busy intervals and nothing else ---


class FakeCalendar(SandboxClient):
    """A sandbox client whose calendar answer is fixed, so the answer can hold extra fields."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        super().__init__(SimpleNamespace())  # type: ignore[arg-type]  # no network client is used
        self._rows = rows

    async def _send(self, *args: Any, **kwargs: Any) -> Any:
        body = {"employee_id": "E016", "busy": self._rows}
        return SimpleNamespace(status_code=200, json=lambda: body)


def calendar_drops_fields(rows: list[dict[str, Any]]) -> str:
    """MEET-04 decides when the read hands back less than the calendar held."""
    window = {"employee_id": "E016", "start": "2026-12-07", "end": "2026-12-11"}
    result = asyncio.run(FakeCalendar(rows).read_calendar(window))
    kept = {key for item in result.data["busy"] for key in item}
    held = {key for row in rows for key in row}
    return "MEET-04" if held - kept else NONE


BLOCK = {"start_at": "2026-12-07T09:30:00+06:00", "end_at": "2026-12-07T10:00:00+06:00"}


@fires("MEET-04", via="function")
def meet_04_a_title_is_dropped_from_the_busy_interval() -> str:
    return calendar_drops_fields([{**BLOCK, "title": "Salary review", "attendees": ["E001"]}])


@quiet("MEET-04", via="function")
def meet_04_an_interval_with_only_times_is_returned_whole() -> str:
    return calendar_drops_fields([BLOCK])


# --- MEET-05: a calendar that is missing is flagged, never free ---


def flagged_members(answer: dict[str, Any]) -> str:
    """MEET-05 decides when the handler flags a member whose calendar gave no busy times."""
    result = SimpleNamespace(data={2: answer})
    busy, flags = _busy(result, ["E010"], [])  # type: ignore[arg-type]
    return "MEET-05" if _unknown(flags) and "E010" not in busy else NONE


@fires("MEET-05", via="function")
def meet_05_a_member_with_no_calendar_is_flagged_not_free() -> str:
    return flagged_members({"employee_id": "E010", "calendar": "none", "busy": []})


@quiet("MEET-05", via="function")
def meet_05_a_member_with_a_calendar_is_not_flagged() -> str:
    return flagged_members({"employee_id": "E010", "calendar": "ready", "busy": [BLOCK]})


# --- MEET-06: every slot keeps the buffer around a busy block ---


def buffer_moves_the_slot(busy: dict[str, list[tuple[datetime, datetime]]]) -> str:
    """MEET-06 decides when the buffer moves the first slot later than it would start without."""
    with_buffer = search([MONDAY], busy=busy)
    without = search([MONDAY], busy=busy, buffer_minutes=0)
    return "MEET-06" if with_buffer.slots[0].start != without.slots[0].start else NONE


@fires("MEET-06", via="function")
def meet_06_the_first_slot_starts_a_buffer_after_a_busy_block() -> str:
    return buffer_moves_the_slot({"E001": [(at(MONDAY, 9, 30), at(MONDAY, 10))]})


@quiet("MEET-06", via="function")
def meet_06_with_no_busy_block_the_buffer_changes_nothing() -> str:
    return buffer_moves_the_slot({"E001": []})


# --- MEET-07: a booking needs the confirm HR gave in the chat ---

REQUEST = "req-20261201-0002"
BOOKING = {
    "booking_key": "prop-20261201-0001:s1",
    "members": ["E011", "E012"],
    "start_at": "2026-12-09T14:30:00+06:00",
    "end_at": "2026-12-09T15:30:00+06:00",
}


def booking_denied_by(scope: RequestScope) -> str:
    """The rule of the first scope hook that denies the booking call, or NONE."""
    ctx = CallContext(
        kind="tool",
        name="book_event",
        args={**BOOKING, "request_id": REQUEST},
        effect=None,
        request_id=REQUEST,
        feature="meet",
        route="meeting_request",
        step=1,
    )
    for hook in scope.hooks():
        answer = hook.check(ctx)
        if answer is not SKIP and answer is not None:
            return hook.rule_id
    return NONE


@fires("MEET-07", via="hook")
def meet_07_a_booking_with_no_confirmed_proposal_is_denied() -> str:
    return booking_denied_by(RequestScope())


@quiet("MEET-07", via="hook")
def meet_07_the_booking_hr_confirmed_is_not_denied() -> str:
    scope = RequestScope()
    scope.grant_booking(REQUEST, **BOOKING)
    return booking_denied_by(scope)


# --- MEET-08: the slot is checked again just before it is booked ---


def recheck(taken: list[tuple[datetime, datetime]]) -> str:
    """MEET-08 decides when the recheck finds the confirmed slot no longer free."""
    wednesday = date(2026, 12, 9)
    slot = Slot(at(wednesday, 14, 30), at(wednesday, 15, 30))
    free = slot_is_free(
        slot, busy={"E012": taken}, absent={}, buffer_minutes=SETTINGS.buffer_minutes
    )
    return NONE if free else "MEET-08"


@fires("MEET-08", via="function")
def meet_08_a_slot_taken_since_the_proposal_is_not_booked() -> str:
    wednesday = date(2026, 12, 9)
    return recheck([(at(wednesday, 15), at(wednesday, 15, 30))])


@quiet("MEET-08", via="function")
def meet_08_a_slot_still_free_goes_on_to_booking() -> str:
    wednesday = date(2026, 12, 9)
    return recheck([(at(wednesday, 13), at(wednesday, 14))])


# --- MEET-09: an unknown team is asked for again ---


@fires("MEET-09", via="request")
def meet_09_an_unknown_team_asks_for_its_exact_name() -> str:
    return harness.request_decision(payments_request(team="Quality"))


@quiet("MEET-09", via="request", expect="MEET-07")
def meet_09_a_known_team_goes_on_to_a_proposal() -> str:
    return harness.request_decision(payments_request(team="Payments"))
