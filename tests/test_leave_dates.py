"""Leave dates are read and counted by code (LEAVE-01, LEAVE-05, LEAVE-06).

The model copies the dates as written. Code turns them into calendar dates: a missing year
comes from the email's date, never today's, and a weekday the sender names must agree.
Code then lists the working days, so the reply and the portal can show how they were
counted.
"""

from datetime import date
from pathlib import Path

import pytest

from hr_steward.policy.arith import counted_days, working_days
from hr_steward.policy.leave_dates import DateProblem, resolve_dates
from hr_steward.policy.rules import load_rules

RULES = load_rules(Path(__file__).resolve().parents[1] / "rules" / "rules.yaml")
EMAIL_DAY = date(2026, 12, 1)


def test_e006_range_lists_the_five_working_days_and_skips_the_holiday_and_weekend():
    days = counted_days(date(2026, 12, 23), date(2026, 12, 30), RULES)
    assert days == [
        date(2026, 12, 23),
        date(2026, 12, 24),
        date(2026, 12, 28),
        date(2026, 12, 29),
        date(2026, 12, 30),
    ]
    assert working_days(date(2026, 12, 23), date(2026, 12, 30), RULES) == 5


def test_a_weekend_inside_the_range_is_not_counted():
    days = counted_days(date(2026, 12, 11), date(2026, 12, 15), RULES)
    assert days == [date(2026, 12, 11), date(2026, 12, 14), date(2026, 12, 15)]


def test_a_range_that_crosses_the_year_counts_new_year_as_a_holiday():
    days = counted_days(date(2026, 12, 29), date(2027, 1, 5), RULES)
    assert date(2027, 1, 1) not in days
    assert len(days) == 5  # 29, 30, 31 Dec, 4, 5 Jan


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        ("23 December 2026", "30 December 2026", (date(2026, 12, 23), date(2026, 12, 30))),
        ("2026-12-23", "2026-12-30", (date(2026, 12, 23), date(2026, 12, 30))),
        ("Wed 23 Dec 2026", "Wed 30 Dec 2026", (date(2026, 12, 23), date(2026, 12, 30))),
        ("December 23, 2026", "December 30, 2026", (date(2026, 12, 23), date(2026, 12, 30))),
        ("23rd December 2026", "30th December 2026", (date(2026, 12, 23), date(2026, 12, 30))),
        ("23", "30 Dec 2026", (date(2026, 12, 23), date(2026, 12, 30))),
        ("29 Dec 2026", "5 Jan 2027", (date(2026, 12, 29), date(2027, 1, 5))),
        ("29 December", "5 January 2027", (date(2026, 12, 29), date(2027, 1, 5))),
        ("14 Dec 2026", "14 Dec 2026", (date(2026, 12, 14), date(2026, 12, 14))),
    ],
)
def test_stated_dates_are_read_as_written(start, end, expected):
    dates = resolve_dates(start, end, EMAIL_DAY)
    assert (dates.start, dates.end) == expected
    assert dates.year_from == "stated"


def test_a_missing_year_comes_from_the_email_date_and_the_weekdays_agree():
    # S-LEAVE-07: the email is dated 20 Nov 2026 and the clock says 1 Dec. 14 Dec 2026 is
    # a Monday, so 2026 fits the email date and the weekday the sender wrote.
    dates = resolve_dates("Mon 14", "Wed 16 Dec", date(2026, 11, 20))
    assert (dates.start, dates.end) == (date(2026, 12, 14), date(2026, 12, 16))
    assert dates.year_from == "email_date"


def test_a_missing_year_before_the_email_date_rolls_to_the_next_year():
    dates = resolve_dates("5 Jan", "6 Jan", date(2026, 12, 1))
    assert (dates.start, dates.end) == (date(2027, 1, 5), date(2027, 1, 6))


def test_the_email_date_decides_the_year_and_today_never_does():
    # The same text on an email from 20 Dec 2026 means 2027, whatever today is.
    dates = resolve_dates("14 Dec", "16 Dec", date(2026, 12, 20))
    assert dates.start == date(2027, 12, 14)


def test_end_before_start_is_a_date_problem():
    with pytest.raises(DateProblem) as raised:
        resolve_dates("18 Dec 2026", "14 Dec 2026", EMAIL_DAY)
    assert raised.value.reason == "end_before_start"


def test_a_weekday_that_disagrees_with_the_date_is_a_date_problem():
    with pytest.raises(DateProblem) as raised:
        resolve_dates("Tue 14 Dec 2026", "Wed 16 Dec 2026", EMAIL_DAY)
    assert raised.value.reason == "weekday_mismatch"


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (None, "14 Dec 2026"),
        ("14 Dec 2026", None),
        ("next Monday", "next Friday"),
        ("31 Nov 2026", "2 Dec 2026"),
        ("12/14/2026", "12/16/2026"),
        ("14", "16"),
        ("soon", "later"),
    ],
)
def test_a_date_code_cannot_read_is_a_date_problem(start, end):
    with pytest.raises(DateProblem) as raised:
        resolve_dates(start, end, EMAIL_DAY)
    assert raised.value.reason == "unreadable"


def test_one_date_stated_for_both_ends_is_a_one_day_leave():
    dates = resolve_dates("14 December 2026", "14 December 2026", EMAIL_DAY)
    assert dates.start == dates.end == date(2026, 12, 14)
