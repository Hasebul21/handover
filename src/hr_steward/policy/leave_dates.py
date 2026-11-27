"""Leave dates as code reads them (LEAVE-05, LEAVE-06).

The model copies the start and end dates exactly as the sender wrote them. This module
turns that text into calendar dates, and refuses what it cannot read for certain:

- A date is a day of the month, a month name, and an optional year and weekday, in either
  order ("23 Dec 2026", "Wed 23 December", "December 23, 2026"), or an ISO date.
- The start may leave out what the end states: "23" to "30 Dec 2026" is 23 to 30 Dec 2026.
- A missing year comes from the email's date, never today's (LEAVE-06): the first date on
  or after the email's day. The end takes the first year that puts it on or after the start.
- A weekday the sender names must fall on the date, or the dates are not certain.
- Numeric forms such as 12/14/2026 are refused: day and month order is ambiguous.

A problem is a `DateProblem` with a reason. The handler answers it with `needs_info`.
"""

import re
from dataclasses import dataclass
from datetime import date

MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
ISO = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
WORD = re.compile(r"[a-z]+|\d+")
MAX_TEXT = 40


class DateProblem(ValueError):
    """The dates cannot be used. `reason` is unreadable, end_before_start or
    weekday_mismatch."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class LeaveDates:
    start: date
    end: date
    year_from: str  # "stated", or "email_date" when the year was taken from the email


@dataclass(frozen=True)
class _Parts:
    day: int
    month: int | None
    year: int | None
    weekday: int | None


def resolve_dates(start_text: str | None, end_text: str | None, email_day: date) -> LeaveDates:
    if not start_text or not end_text:
        raise DateProblem("unreadable")
    start, end = _parts(start_text), _parts(end_text)
    if start.month is None and end.month is None:
        raise DateProblem("unreadable")
    start_month = start.month if start.month is not None else end.month
    end_month = end.month if end.month is not None else start_month
    assert start_month is not None and end_month is not None

    year_from = "stated"
    if start.year is not None:
        start_year = start.year
    elif end.year is not None:
        # "29 Dec" to "5 Jan 2027": a start month after the end month is the year before.
        start_year = end.year - 1 if (start_month, start.day) > (end_month, end.day) else end.year
    else:
        year_from = "email_date"
        start_year = email_day.year
        if _day(start_year, start_month, start.day) < email_day:
            start_year += 1
    first = _day(start_year, start_month, start.day)

    if end.year is not None:
        last = _day(end.year, end_month, end.day)
    else:
        last = _day(start_year, end_month, end.day)
        if last < first:
            last = _day(start_year + 1, end_month, end.day)

    for parts, day in ((start, first), (end, last)):
        if parts.weekday is not None and day.weekday() != parts.weekday:
            raise DateProblem("weekday_mismatch")
    if last < first:
        raise DateProblem("end_before_start")
    return LeaveDates(first, last, year_from)


def _day(year: int, month: int, day: int) -> date:
    try:
        return date(year, month, day)
    except ValueError:
        raise DateProblem("unreadable") from None


def _parts(text: str) -> _Parts:
    text = text.strip().casefold()
    if len(text) > MAX_TEXT or "/" in text:
        raise DateProblem("unreadable")
    iso = ISO.fullmatch(text)
    if iso:
        found = _day(int(iso[1]), int(iso[2]), int(iso[3]))
        return _Parts(found.day, found.month, found.year, None)
    day = month = year = weekday = None
    for token in WORD.findall(text):
        if token.isdigit():
            number = int(token)
            if len(token) == 4 and year is None:
                year = number
            elif len(token) <= 2 and day is None and 1 <= number <= 31:
                day = number
            else:
                raise DateProblem("unreadable")
        elif token in ("st", "nd", "rd", "th", "of"):
            continue
        elif token[:3] in MONTHS and month is None and _month_word(token):
            month = MONTHS[token[:3]]
        elif token[:3] in WEEKDAYS and weekday is None and _weekday_word(token):
            weekday = WEEKDAYS.index(token[:3])
        else:
            raise DateProblem("unreadable")
    if day is None:
        raise DateProblem("unreadable")
    return _Parts(day, month, year, weekday)


MONTH_NAMES = (
    "january", "february", "march", "april", "may", "june", "july",
    "august", "september", "october", "november", "december", "sept",
)  # fmt: skip
WEEKDAY_NAMES = (
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "tues", "weds", "thur", "thurs",
)  # fmt: skip


def _month_word(token: str) -> bool:
    return len(token) == 3 or token in MONTH_NAMES


def _weekday_word(token: str) -> bool:
    return len(token) == 3 or token in WEEKDAY_NAMES
