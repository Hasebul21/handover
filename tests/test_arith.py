"""Leave days and fund totals are computed by code from the rules file, never by the model."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from hr_steward.policy.arith import fund_remaining, money, working_days
from hr_steward.policy.rules import load_rules

RULES = load_rules(Path(__file__).resolve().parents[1] / "rules" / "rules.yaml")


def test_e006_december_request_is_five_working_days_whatever_the_sender_says():
    # 23 to 30 Dec 2026: a weekend on 26 and 27, and a holiday on 25 Dec. The sender said 6.
    assert working_days(date(2026, 12, 23), date(2026, 12, 30), RULES) == 5


@pytest.mark.parametrize(
    ("start", "end", "days"),
    [
        (date(2026, 12, 1), date(2026, 12, 1), 1),  # a Tuesday
        (date(2026, 12, 5), date(2026, 12, 6), 0),  # a weekend
        (date(2026, 11, 16), date(2026, 11, 16), 0),  # Foundation Day
        (date(2026, 11, 16), date(2026, 11, 20), 4),
        (date(2026, 12, 28), date(2027, 1, 4), 5),  # 1 Jan is a holiday
    ],
)
def test_weekends_and_holidays_come_from_the_rules_file(start, end, days):
    assert working_days(start, end, RULES) == days


def test_an_end_before_the_start_is_refused():
    with pytest.raises(ValueError):
        working_days(date(2026, 12, 30), date(2026, 12, 23), RULES)


def test_fund_remaining_is_the_yearly_limit_less_what_was_spent():
    assert fund_remaining([money(900)], RULES) == Decimal("100.00")
    assert fund_remaining([], RULES) == Decimal("1000.00")
    assert fund_remaining([money(1000)], RULES) == Decimal("0.00")


def test_money_is_exact_to_the_cent():
    assert money(0.1) + money(0.2) == Decimal("0.30")
    assert money("249.50") == Decimal("249.50")
    assert fund_remaining([money(0.1)] * 3, RULES) == Decimal("999.70")


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1, True, "lots"])
def test_bad_money_is_refused(bad):
    with pytest.raises(ValueError):
        money(bad)
