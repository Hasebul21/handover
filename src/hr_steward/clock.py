"""The one place that reads the wall clock and decides "today".

Every other module asks this one. A test fails if another module reads the clock
directly for a date or keeps its own copy of the company time zone.
"""

from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

COMPANY_TZ = timezone(timedelta(hours=6))  # Asia/Dhaka, no daylight saving


def now() -> datetime:
    """The current moment in the company time zone. The only wall-clock read."""
    return datetime.now(COMPANY_TZ)


def utc_now() -> datetime:
    """The current moment in UTC, for trace and record timestamps."""
    return now().astimezone(UTC)


def today(rule: Any = None, *, at: datetime | None = None) -> date:
    """Today's date.

    `rule` is the rules file's `clock` section: in `fixed` mode its date is today,
    whatever the time. Otherwise today is the date in Asia/Dhaka of `at`, or of now.
    """
    if rule is not None and rule.mode == "fixed":
        return date.fromisoformat(rule.today)
    moment = at if at is not None else now()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=COMPANY_TZ)
    return moment.astimezone(COMPANY_TZ).date()


def day_stamp() -> str:
    """Today's calendar date as YYYYMMDD, for run and request IDs."""
    return today().strftime("%Y%m%d")
