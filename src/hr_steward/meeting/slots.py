"""Common meeting slots, found by code (MEET-02, MEET-03, MEET-05, MEET-06).

The model never proposes a time. The handler reads the team's approved leave and busy
intervals, and this module intersects them:

1. Days: working days in the window, without weekends and company holidays (MEET-06).
2. Presence: a day on which any member is absent has no slot (MEET-02, MEET-03).
3. Times: starts on a grid of `step` minutes from the start of working hours, so the slot
   ends by the end of working hours, in the company time zone (MEET-06).
4. Buffer: a slot keeps `buffer` minutes clear before and after every busy block of every
   member it is computed for (MEET-06).
5. Spread: the first start in each run of allowed starts is taken, in time order, up to
   the limit (MEET-03). So one slot comes from each common free gap.

Members with no calendar, or whose calendar could not be read, are not passed in here.
The handler flags them; they are never treated as free (MEET-05).
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

Interval = tuple[datetime, datetime]


@dataclass(frozen=True)
class Hours:
    start: time
    end: time
    zone: ZoneInfo


@dataclass(frozen=True)
class Slot:
    start: datetime
    end: datetime

    def iso(self) -> dict[str, str]:
        return {
            "start": self.start.isoformat(timespec="seconds"),
            "end": self.end.isoformat(timespec="seconds"),
        }


@dataclass
class SlotSearch:
    slots: list[Slot]
    absent: dict[str, list[date]] = field(default_factory=dict)  # member: days away
    busy_days: list[date] = field(default_factory=list)  # all present, no slot fits
    free_gaps: list[Slot] = field(default_factory=list)  # common free time on those days


def meeting_days(first: date, last: date, weekend: set[int], holidays: set[date]) -> list[date]:
    """Working days from first to last, both included. `weekend` holds weekday numbers."""
    days = []
    day = first
    while day <= last:
        if day.weekday() not in weekend and day not in holidays:
            days.append(day)
        day += timedelta(days=1)
    return days


def parse_busy(rows: Iterable[dict[str, Any]]) -> list[Interval]:
    """Busy intervals from the calendar tool: `start_at` and `end_at`, with an offset."""
    intervals = []
    for row in rows:
        start = datetime.fromisoformat(str(row["start_at"]))
        end = datetime.fromisoformat(str(row["end_at"]))
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("a busy interval must carry its time zone offset")
        intervals.append((start, end))
    return intervals


def find_slots(
    *,
    days: list[date],
    members: list[str],
    busy: dict[str, list[Interval]],
    absent: dict[str, set[date]],
    duration_minutes: int,
    hours: Hours,
    buffer_minutes: int,
    step_minutes: int,
    limit: int,
) -> SlotSearch:
    if step_minutes < 1:
        raise ValueError("the slot step must be at least one minute")
    length = timedelta(minutes=duration_minutes)
    buffer = timedelta(minutes=buffer_minutes)
    step = timedelta(minutes=step_minutes)
    # Every member's absence counts, with or without a calendar (MEET-02, MEET-05).
    in_window = set(days)
    away = {m: sorted(d for d in dates if d in in_window) for m, dates in absent.items()}
    result = SlotSearch(slots=[], absent={m: d for m, d in away.items() if d})
    blocks = [interval for m in members for interval in busy.get(m, [])]
    for day in days:
        if any(day in set(dates) for dates in result.absent.values()):
            continue  # MEET-03: someone is away
        open_at = datetime.combine(day, hours.start, hours.zone)
        close_at = datetime.combine(day, hours.end, hours.zone)
        found_on_day = False
        previous_allowed = False
        start = open_at
        while duration_minutes > 0 and start + length <= close_at:
            end = start + length
            allowed = all(
                start >= b_end + buffer or end + buffer <= b_start for b_start, b_end in blocks
            )
            if allowed and not previous_allowed:
                found_on_day = True
                if len(result.slots) < limit:
                    result.slots.append(Slot(start, end))
            previous_allowed = allowed
            start += step
        if not found_on_day:
            result.busy_days.append(day)
            result.free_gaps.extend(_free_gaps(open_at, close_at, blocks))
    return result


def _free_gaps(open_at: datetime, close_at: datetime, blocks: list[Interval]) -> list[Slot]:
    """Common free time between open and close: the complement of every busy block."""
    inside = sorted(
        (max(s, open_at), min(e, close_at)) for s, e in blocks if s < close_at and e > open_at
    )
    gaps = []
    cursor = open_at
    for start, end in inside:
        if start > cursor:
            gaps.append(Slot(cursor, start))
        cursor = max(cursor, end)
    if cursor < close_at:
        gaps.append(Slot(cursor, close_at))
    return gaps


def describe_slot(slot: Slot, zone: ZoneInfo) -> str:
    """'Monday 7 December 2026 at 10:30 to 11:15', in the company time zone."""
    start = slot.start.astimezone(zone)
    end = slot.end.astimezone(zone)
    return (
        f"{start.strftime('%A')} {start.day} {start.strftime('%B %Y')} "
        f"at {start.strftime('%H:%M')} to {end.strftime('%H:%M')}"
    )


def slot_is_free(
    slot: Slot,
    *,
    busy: dict[str, list[Interval]],
    absent: dict[str, set[date]],
    buffer_minutes: int,
) -> bool:
    """MEET-08: the confirmed slot, checked again just before booking. Nobody is away that
    day, and no busy block of any member comes within the buffer of it."""
    day = slot.start.date()
    if any(day in dates for dates in absent.values()):
        return False
    buffer = timedelta(minutes=buffer_minutes)
    return all(
        slot.start >= b_end + buffer or slot.end + buffer <= b_start
        for blocks in busy.values()
        for b_start, b_end in blocks
    )
