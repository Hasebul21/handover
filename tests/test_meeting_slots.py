"""Meeting slots in code (MEET-02, MEET-03, MEET-05, MEET-06): no model, no HR system.

The handler gives this module the team's busy intervals and absent days, and it returns
up to 3 slots: inside working hours in Asia/Dhaka, on working days when every member is
present, with a 15-minute buffer around every busy block, on a 30-minute grid. The first
start in each common free gap is taken, in time order, so the slots spread across the day
and the window.
"""

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pytest

from hr_steward.meeting.slots import (
    Hours,
    describe_slot,
    find_slots,
    meeting_days,
    parse_busy,
    slot_is_free,
)

DHAKA = ZoneInfo("Asia/Dhaka")
HOURS = Hours(time(9, 0), time(17, 0), DHAKA)
WEEKEND = {5, 6}
HOLIDAYS = {date(2026, 12, 25)}
WINDOW_A = meeting_days(date(2026, 12, 7), date(2026, 12, 11), WEEKEND, HOLIDAYS)


def at(day: int, hh: int, mm: int = 0) -> datetime:
    return datetime(2026, 12, day, hh, mm, tzinfo=DHAKA)


def data_team_busy() -> dict[str, list[tuple[datetime, datetime]]]:
    """T4 Data: every member busy 09:30 to 10:00 and 13:00 to 14:00 on each weekday."""
    busy = {}
    for member in ("E016", "E017", "E018", "E019", "E020"):
        busy[member] = [
            interval
            for day in range(7, 19)
            for interval in ((at(day, 9, 30), at(day, 10)), (at(day, 13), at(day, 14)))
        ]
    return busy


def payments_busy() -> dict[str, list[tuple[datetime, datetime]]]:
    """T3 Payments, as file 01 seeds it: only Wednesdays have common free time."""
    busy: dict[str, list[tuple[datetime, datetime]]] = {
        m: [] for m in ("E011", "E012", "E013", "E014", "E015")
    }
    for day in range(7, 12):
        wednesday = day == 9
        for member in busy:
            busy[member].append((at(day, 13), at(day, 14)))
        busy["E011"].append((at(day, 9), at(day, 12)))
        if not wednesday:
            busy["E012"].append((at(day, 11), at(day, 15)))
        busy["E013"].append((at(day, 16 if wednesday else 15), at(day, 17)))
        busy["E014"].append((at(day, 9), at(day, 10)))
        busy["E015"].append((at(day, 9), at(day, 10)))
    return busy


def search(busy, absent=None, duration=60, limit=3):
    return find_slots(
        days=WINDOW_A,
        members=sorted(busy),
        busy=busy,
        absent=absent or {},
        duration_minutes=duration,
        hours=HOURS,
        buffer_minutes=15,
        step_minutes=30,
        limit=limit,
    )


# --- MEET-06: working days, hours, time zone, buffer ---


def test_meeting_days_leave_out_weekends_and_company_holidays():
    days = meeting_days(date(2026, 12, 21), date(2026, 12, 28), WEEKEND, HOLIDAYS)
    assert days == [date(2026, 12, d) for d in (21, 22, 23, 24, 28)]


def test_the_first_start_in_each_free_gap_is_taken_in_time_order():
    # File 04's sample: T4, 45 minutes, window A. 10:30 is the first start after the
    # 09:30 to 10:00 block plus the buffer; 14:30 is the first after 13:00 to 14:00.
    result = search(data_team_busy(), absent={"E016": {date(2026, 12, 8)}}, duration=45)
    assert [s.start for s in result.slots] == [at(7, 10, 30), at(7, 14, 30), at(9, 10, 30)]
    assert all(s.end - s.start == (at(7, 10, 45) - at(7, 10)) for s in result.slots)


def test_a_slot_keeps_the_buffer_on_both_sides_of_a_busy_block():
    # 60 minutes after the 09:30 to 10:00 block: 10:00 and 10:15 would touch the buffer.
    busy = {"E001": [(at(7, 9, 30), at(7, 10)), (at(7, 11, 45), at(7, 17))]}
    result = find_slots(
        days=[date(2026, 12, 7)],
        members=["E001"],
        busy=busy,
        absent={},
        duration_minutes=60,
        hours=HOURS,
        buffer_minutes=15,
        step_minutes=30,
        limit=3,
    )
    # 10:30 to 11:30 ends 15 minutes before 11:45: allowed. Nothing else fits.
    assert [s.start for s in result.slots] == [at(7, 10, 30)]


def test_every_slot_sits_inside_working_hours_in_dhaka():
    result = search({"E001": []}, duration=120, limit=50)
    for slot in result.slots:
        local_start = slot.start.astimezone(DHAKA)
        local_end = slot.end.astimezone(DHAKA)
        assert local_start.time() >= time(9, 0)
        assert local_end.time() <= time(17, 0)
        assert local_start.date() == local_end.date()


def test_busy_times_given_in_another_offset_are_compared_as_instants():
    # 03:30 to 04:00 UTC is 09:30 to 10:00 in Dhaka.
    busy = {
        "E001": parse_busy(
            [{"start_at": "2026-12-07T03:30:00+00:00", "end_at": "2026-12-07T04:00:00+00:00"}]
        )
    }
    result = find_slots(
        days=[date(2026, 12, 7)],
        members=["E001"],
        busy=busy,
        absent={},
        duration_minutes=45,
        hours=HOURS,
        buffer_minutes=15,
        step_minutes=30,
        limit=1,
    )
    assert result.slots[0].start == at(7, 10, 30)


# --- MEET-03: slots only on days when everyone is present ---


def test_no_slot_is_proposed_on_a_day_a_member_is_absent():
    # S-MEET-01: E016 is on leave on 8 Dec, so 8 Dec has no slot.
    result = search(data_team_busy(), absent={"E016": {date(2026, 12, 8)}}, limit=50)
    days = {s.start.date() for s in result.slots}
    assert date(2026, 12, 8) not in days
    assert days == {date(2026, 12, d) for d in (7, 9, 10, 11)}
    assert result.absent == {"E016": [date(2026, 12, 8)]}


def test_at_most_the_limit_of_slots_is_proposed():
    assert len(search(data_team_busy()).slots) == 3


def test_payments_has_one_common_slot_on_wednesday_with_the_buffer():
    # S-MEET-03: 12:00 to 13:00 is too short with the buffers; 14:00 to 16:00 gives 14:30.
    result = search(payments_busy())
    assert [(s.start, s.end) for s in result.slots] == [(at(9, 14, 30), at(9, 15, 30))]


def test_a_member_absent_every_day_leaves_no_slot_and_names_the_days():
    # S-MEET-02: E017 is on leave all of window B.
    days = meeting_days(date(2026, 12, 14), date(2026, 12, 18), WEEKEND, HOLIDAYS)
    result = find_slots(
        days=days,
        members=["E016", "E017"],
        busy={"E016": [], "E017": []},
        absent={"E017": set(days)},
        duration_minutes=60,
        hours=HOURS,
        buffer_minutes=15,
        step_minutes=30,
        limit=3,
    )
    assert result.slots == []
    assert result.absent == {"E017": days}
    assert result.busy_days == []


def test_a_meeting_longer_than_every_gap_lists_the_free_gaps_and_the_busy_days():
    # S-MEET-07: a 4-hour meeting with Payments has no gap that long.
    result = search(payments_busy(), duration=240)
    assert result.slots == []
    assert result.busy_days == WINDOW_A
    gaps = [(g.start, g.end) for g in result.free_gaps]
    assert gaps == [(at(9, 12), at(9, 13)), (at(9, 14), at(9, 16))]


def test_a_member_left_out_of_the_members_list_does_not_block_a_slot():
    # MEET-05: a member with no calendar is not in `members`; the slots are for the rest.
    busy = data_team_busy()
    busy.pop("E020")
    result = search(busy)
    assert len(result.slots) == 3


@pytest.mark.parametrize("duration", [0, -30, 481])
def test_a_duration_that_cannot_fit_a_working_day_gives_no_slot(duration):
    assert search({"E001": []}, duration=duration).slots == []


def test_a_slot_is_described_with_weekday_date_and_local_time():
    slot = search(data_team_busy(), duration=45).slots[0]
    assert describe_slot(slot, DHAKA) == "Monday 7 December 2026 at 10:30 to 11:15"


def test_a_member_on_leave_blocks_the_day_even_without_a_calendar():
    # MEET-02 and MEET-05: E010 has no calendar, so it is not in `members`, but its
    # approved leave still means the team is not all present that day.
    busy = data_team_busy()
    result = search(busy, absent={"E010": {date(2026, 12, 7)}}, limit=50)
    assert date(2026, 12, 7) not in {s.start.date() for s in result.slots}
    assert result.absent == {"E010": [date(2026, 12, 7)]}


# --- MEET-08: the recheck of one confirmed slot ---


def test_a_confirmed_slot_is_still_free_when_nothing_changed():
    slot = search(payments_busy()).slots[0]
    assert slot_is_free(slot, busy=payments_busy(), absent={}, buffer_minutes=15)


def test_a_confirmed_slot_taken_since_the_proposal_is_not_free():
    slot = search(payments_busy()).slots[0]  # 9 Dec 14:30 to 15:30
    busy = payments_busy()
    busy["E012"].append((at(9, 15), at(9, 15, 30)))
    assert not slot_is_free(slot, busy=busy, absent={}, buffer_minutes=15)


def test_a_block_inside_the_buffer_takes_the_slot():
    slot = search(payments_busy()).slots[0]  # ends 15:30; a block at 15:40 is inside 15 minutes
    busy = payments_busy()
    busy["E011"].append((at(9, 15, 40), at(9, 15, 55)))
    assert not slot_is_free(slot, busy=busy, absent={}, buffer_minutes=15)


def test_a_confirmed_slot_on_a_day_someone_is_now_on_leave_is_not_free():
    slot = search(payments_busy()).slots[0]
    absent = {"E015": {date(2026, 12, 9)}}
    assert not slot_is_free(slot, busy=payments_busy(), absent=absent, buffer_minutes=15)
