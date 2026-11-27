"""Arithmetic that code owns: working days (LEAVE-01) and fund totals (FUND-01).

The model's numbers never decide anything. A day count the sender states is kept only to
show it next to the count code makes (TPL-02). Money is `Decimal`, rounded to the cent.
"""

import math
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from hr_steward.policy.rules import Rules

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
CENT = Decimal("0.01")
MAX_SPAN_DAYS = 366


def counted_days(start: date, end: date, rules: Rules) -> list[date]:
    """The days from start to end, both included, that are not a weekend day or a holiday.
    The list is what the reply and the portal show as the days counted (LEAVE-01)."""
    if end < start:
        raise ValueError("the end date is before the start date")
    if (end - start).days > MAX_SPAN_DAYS:
        raise ValueError("the range is longer than a year")
    calendar = rules.data.calendar
    weekend = {WEEKDAYS.index(day) for day in calendar.weekend}
    holidays = {date.fromisoformat(h.date) for h in calendar.holidays}
    days = []
    day = start
    while day <= end:
        if day.weekday() not in weekend and day not in holidays:
            days.append(day)
        day += timedelta(days=1)
    return days


def working_days(start: date, end: date, rules: Rules) -> int:
    """How many working days the range holds."""
    return len(counted_days(start, end, rules))


def money(value: object) -> Decimal:
    """A non-negative amount in US dollars, exact to the cent."""
    if isinstance(value, bool) or not isinstance(value, int | float | str | Decimal):
        raise ValueError("an amount must be a number")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("an amount must be finite")
    try:
        amount = Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise ValueError("an amount must be a number") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError("an amount must be zero or more")
    return amount


def fund_remaining(spent: Iterable[Decimal], rules: Rules) -> Decimal:
    """The yearly limit less what the ledger shows as spent this year."""
    limit = money(rules.data.fund.yearly_limit)
    return limit - sum(spent, Decimal("0.00"))
