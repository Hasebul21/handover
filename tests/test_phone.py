"""Mobile number normalising and the Bangladesh mobile format (INFO-03, INFO-07)."""

import pytest

from hr_steward.phone import is_valid_bd_mobile, normalise_mobile


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("+880 1000 000 001", "+8801000000001"),
        ("+880-1000-000-001", "+8801000000001"),
        ("(+880) 1000.000.001", "+8801000000001"),
        ("01000 000 001", "+8801000000001"),
        ("1000000001", "+8801000000001"),
        ("8801000000001", "+8801000000001"),
    ],
)
def test_normalise_strips_separators_and_adds_the_country_code(raw, expected):
    assert normalise_mobile(raw) == expected


def test_normalise_keeps_letters_so_the_format_check_can_reject_them():
    assert normalise_mobile("01x-abc") == "+8801xabc"
    assert not is_valid_bd_mobile(normalise_mobile("01x-abc"))


@pytest.mark.parametrize(
    ("number", "valid"),
    [
        ("+8801000000001", True),
        ("+8801712345678", True),
        ("+880100000000", False),  # one digit short
        ("+88010000000012", False),  # one digit long
        ("+8802000000001", False),  # not a mobile prefix
        ("8801000000001", False),  # no plus
        ("", False),
    ],
)
def test_the_format_is_plus_8801_and_nine_digits(number, valid):
    assert is_valid_bd_mobile(number) is valid
