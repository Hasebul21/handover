"""The synthetic roster: 25 invented employees in 5 teams, with the cast traits."""

import re

from hr_steward.phone import is_valid_bd_mobile, normalise_mobile
from hr_steward.sandbox.roster import (
    EMPLOYEE_IDS,
    EMPLOYEES,
    SPARE_MOBILES,
    TEAMS,
    employee,
)


def test_there_are_25_employees_with_sequential_ids():
    assert EMPLOYEE_IDS == tuple(f"E{n:03d}" for n in range(1, 26))
    assert [e.employee_id for e in EMPLOYEES] == list(EMPLOYEE_IDS)


def test_names_emails_and_mobiles_are_unique():
    assert len({e.full_name for e in EMPLOYEES}) == 25
    assert len({e.official_email for e in EMPLOYEES}) == 25
    assert len({normalise_mobile(e.mobile_number) for e in EMPLOYEES}) == 25


def test_every_email_is_first_dot_last_at_the_official_domain():
    for e in EMPLOYEES:
        first, last = e.full_name.lower().split()
        assert e.official_email == f"{first}.{last}@acme.example"


def test_mobiles_follow_the_fake_pattern():
    for n, e in enumerate(EMPLOYEES, start=1):
        assert e.mobile_number == f"+880 1000 000 {n:03d}"
        assert is_valid_bd_mobile(normalise_mobile(e.mobile_number))


def test_emergency_numbers_are_30_plus_the_number_except_e015():
    for n, e in enumerate(EMPLOYEES, start=1):
        if e.employee_id == "E015":
            continue
        assert e.emergency_contact_mobile_number == f"+880 1000 000 {30 + n:03d}"


def test_e015_emergency_number_equals_e017_mobile():
    assert employee("E015").emergency_contact_mobile_number == employee("E017").mobile_number


def test_five_teams_of_five():
    assert [(t.team_id, t.name) for t in TEAMS] == [
        ("T1", "Leadership"),
        ("T2", "Platform"),
        ("T3", "Payments"),
        ("T4", "Data"),
        ("T5", "People"),
    ]
    for index, team in enumerate(TEAMS):
        members = [e.employee_id for e in EMPLOYEES if e.team_id == team.team_id]
        assert members == [f"E{n:03d}" for n in range(index * 5 + 1, index * 5 + 6)]


def test_start_and_end_dates_of_the_cast():
    assert employee("E008").start_date == "2026-11-12"
    assert employee("E009").end_date == "2026-11-20"
    assert [e.employee_id for e in EMPLOYEES if e.end_date is not None] == ["E009"]
    assert all(e.start_date < "2026-10-01" for e in EMPLOYEES if e.employee_id != "E008")


def test_spare_numbers_belong_to_nobody():
    assert SPARE_MOBILES == tuple(f"+880 1000 000 {n:03d}" for n in range(90, 100))
    held = {normalise_mobile(e.mobile_number) for e in EMPLOYEES}
    held |= {normalise_mobile(e.emergency_contact_mobile_number) for e in EMPLOYEES}
    assert not held & {normalise_mobile(n) for n in SPARE_MOBILES}


def test_addresses_are_generic_and_every_record_is_synthetic():
    for n, e in enumerate(EMPLOYEES, start=1):
        assert e.address == f"Address {n:03d}, Sample Road, Exampleville"
        assert re.fullmatch(r"[a-z.]+@acme\.example", e.official_email)


def test_roles_are_fixed_for_the_leaders_and_hr():
    assert employee("E001").job_role == "Chief Executive"
    assert {employee(i).job_role for i in ("E021", "E022", "E023")} == {"HR Partner"}


def test_an_unknown_id_raises():
    import pytest

    with pytest.raises(KeyError):
        employee("E099")
