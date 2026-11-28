"""REPORT-01: which month a report covers.

With no month given, the report covers the previous full month. A month that HR names is
read by code, never by the model: a month name with or without a year, `YYYY-MM`, or "last
month". A name with no year is the most recent such month that has ended. A month that has
not ended yet, or text that is not one month, is refused, and HR is asked again.
"""

import calendar
import re
from datetime import date, timedelta

MONTHS = {name.lower(): n for n, name in enumerate(calendar.month_name) if name}
MONTHS.update({name.lower(): n for n, name in enumerate(calendar.month_abbr) if name})
MONTHS["sept"] = 9
ISO_MONTH = re.compile(r"(\d{4})-(\d{2})")
NAMED = re.compile(r"([a-z]+)\.?(?:\s+(\d{4}))?")
PREVIOUS = re.compile(r"(?:the\s+)?(?:last|previous)\s+(?:full\s+)?month")
FILLER = re.compile(r"\b(?:the|of|for|month)\b")


class MonthError(ValueError):
    """The text does not name one month that has ended."""


def previous_full_month(today: date) -> str:
    year, month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
    return f"{year:04d}-{month:02d}"


def month_bounds(month: str) -> tuple[date, date]:
    match = ISO_MONTH.fullmatch(month)
    if match is None or not 1 <= int(match.group(2)) <= 12:
        raise MonthError("not a month written YYYY-MM")
    year, number = int(match.group(1)), int(match.group(2))
    return date(year, number, 1), date(year, number, calendar.monthrange(year, number)[1])


def next_month(month: str) -> str:
    first, last = month_bounds(month)
    return (last + timedelta(days=1)).strftime("%Y-%m")


def month_before(month: str) -> str:
    first, _ = month_bounds(month)
    return previous_full_month(first)


def has_ended(month: str, today: date) -> bool:
    return month_bounds(month)[1] < today


def resolve_month(text: str | None, today: date) -> str:
    """The month as YYYY-MM. None gives the previous full month."""
    if text is None:
        return previous_full_month(today)
    words = " ".join(str(text).lower().replace(",", " ").split())
    if not words:
        raise MonthError("no month given")
    if PREVIOUS.fullmatch(words):
        return previous_full_month(today)
    if ISO_MONTH.fullmatch(words):
        month = words
    else:
        named = NAMED.fullmatch(" ".join(FILLER.sub(" ", words).split()))
        if named is None or named.group(1) not in MONTHS:
            raise MonthError("not one month")
        number = MONTHS[named.group(1)]
        if named.group(2) is not None:
            month = f"{int(named.group(2)):04d}-{number:02d}"
        else:
            year = (
                today.year
                if date(today.year, number, 1) < today.replace(day=1)
                else (today.year - 1)
            )
            month = f"{year:04d}-{number:02d}"
    if not has_ended(month, today):
        raise MonthError("the month has not ended")
    return month
