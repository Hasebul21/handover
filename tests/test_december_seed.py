"""December attendance for the tour's sandbox.

The tour moves the sandbox date into January, so the loop builds the December report. The
default seed has attendance for October and November only, so that report read "data gap
517" and "review items 517". The tour's sandbox is seeded through the same generator for
one more month. The default seed does not change: its digest and its counts are pinned in
other test files, and a test here checks them again.
"""

import shutil
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import pytest

from handover.policy.rules import load_rules
from handover.sandbox import seed as seed_module
from handover.sandbox.seed import SeedPolicy, seed_database, table_digest
from handover.tour import TOUR_ATTENDANCE_LAST, Tour

from support.portal import demo_workspace
from support.workspace import REPO, make_workspace, run_cli

SHIPPED = REPO / "rules" / "rules.yaml"
DEFAULT_DIGEST = "5ff09d77c3d07ceecbed01369b0444ad041b5f2f64dac9aaffbbdcbafb0eda09"
HOLIDAY = "2026-12-25"
DECEMBER = [date(2026, 12, 1) + timedelta(n) for n in range(31)]
WORKING = [d.isoformat() for d in DECEMBER if d.weekday() < 5 and d.isoformat() != HOLIDAY]
LEFT = "E009"  # left on 2026-11-20


def build(path: Path, last: date | None) -> sqlite3.Connection:
    policy = SeedPolicy.from_rules(load_rules(SHIPPED))
    if last is not None:
        policy = SeedPolicy.from_rules(load_rules(SHIPPED), attendance_last=last)
    seed_database(path, policy)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


@pytest.fixture(scope="module")
def default_db(tmp_path_factory):
    conn = build(tmp_path_factory.mktemp("default") / "a.db", None)
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def december_db(tmp_path_factory):
    conn = build(tmp_path_factory.mktemp("december") / "a.db", TOUR_ATTENDANCE_LAST)
    yield conn
    conn.close()


def column(db, sql, *args):
    return [r[0] for r in db.execute(sql, args).fetchall()]


# --- the default seed does not move ---------------------------------------------------------


def test_the_default_seed_keeps_its_digest_and_stops_on_30_november(default_db):
    assert table_digest(default_db) == DEFAULT_DIGEST
    assert default_db.execute("SELECT MAX(work_date) FROM attendance").fetchone()[0] == "2026-11-30"
    assert default_db.execute("SELECT COUNT(*) FROM attendance").fetchone()[0] == 1014


def test_the_tour_seed_ends_on_the_last_day_of_december():
    assert TOUR_ATTENDANCE_LAST == date(2026, 12, 31)


# Pinned on purpose, like the default digest in test_sandbox_seed.py: change the generator, the
# cast or the tour's window and this changes. The tour prints it when it resets the sandbox.
TOUR_DIGEST = "e9cb4a62887a20f37ea68dda228592b861e81fb5ed7247dd92565f0588e88392"


def test_the_tour_seed_digest_is_pinned_and_the_counts_are_the_default_plus_december(december_db):
    assert table_digest(december_db) == TOUR_DIGEST
    assert december_db.execute("SELECT COUNT(*) FROM attendance").fetchone()[0] == 1542


# --- the extended seed: the same generator, one more month ----------------------------------


def test_the_extended_seed_has_a_new_digest_that_is_stable(tmp_path, december_db):
    again = build(tmp_path / "b.db", TOUR_ATTENDANCE_LAST)
    assert table_digest(december_db) == table_digest(again)
    assert table_digest(december_db) != DEFAULT_DIGEST


def test_october_and_november_rows_are_the_same_rows(default_db, december_db):
    sql = (
        "SELECT employee_id, work_date, status, check_in, check_out, source, note, work_mode "
        "FROM attendance WHERE work_date <= '2026-11-30' ORDER BY 1, 2, 6, 3"
    )
    before = [tuple(r) for r in default_db.execute(sql)]
    after = [tuple(r) for r in december_db.execute(sql)]
    assert after == before


def test_every_employee_has_a_row_on_each_working_day_of_december(december_db):
    for employee_id in column(december_db, "SELECT employee_id FROM employees ORDER BY 1"):
        days = column(
            december_db,
            "SELECT work_date FROM attendance "
            "WHERE employee_id = ? AND work_date >= '2026-12-01' ORDER BY 1",
            employee_id,
        )
        want = [] if employee_id == LEFT else WORKING
        assert days == want, employee_id


def test_nobody_has_a_row_on_the_december_holiday_or_a_weekend(december_db):
    assert (
        december_db.execute(
            "SELECT COUNT(*) FROM attendance WHERE work_date = ?", (HOLIDAY,)
        ).fetchone()[0]
        == 0
    )
    for day in column(december_db, "SELECT DISTINCT work_date FROM attendance"):
        assert date.fromisoformat(day).weekday() < 5, day


def test_the_only_december_absences_are_the_two_approved_leave_records(december_db):
    absent = [
        tuple(r)
        for r in december_db.execute(
            "SELECT employee_id, work_date FROM attendance "
            "WHERE work_date >= '2026-12-01' AND status = 'absent' ORDER BY 1, 2"
        )
    ]
    assert absent == [("E016", "2026-12-08")] + [
        ("E017", f"2026-12-{d}") for d in (14, 15, 16, 17, 18)
    ]
    leave = [
        tuple(r)
        for r in december_db.execute(
            "SELECT employee_id, start_date, end_date FROM leave_records "
            "WHERE start_date >= '2026-12-01' ORDER BY 1"
        )
    ]
    assert leave == [("E016", "2026-12-08", "2026-12-08"), ("E017", "2026-12-14", "2026-12-18")]


def test_a_december_row_comes_from_the_same_generator(december_db):
    row = december_db.execute(
        "SELECT status, check_in, check_out, source FROM attendance "
        "WHERE employee_id = 'E001' AND work_date = '2026-12-02'"
    ).fetchone()
    expected = seed_module._normal_row("E001", date(2026, 12, 2))
    assert tuple(row) == ("present", expected[3], expected[4], "badge")


def test_platform_works_remotely_on_december_fridays(december_db):
    modes = column(
        december_db,
        "SELECT DISTINCT work_mode FROM attendance WHERE employee_id = 'E006' "
        "AND work_date = '2026-12-04'",
    )
    assert modes == ["remote"]


def test_the_row_count_is_the_default_plus_24_people_times_22_days(default_db, december_db):
    default = default_db.execute("SELECT COUNT(*) FROM attendance").fetchone()[0]
    extended = december_db.execute("SELECT COUNT(*) FROM attendance").fetchone()[0]
    assert extended - default == 24 * 22 == 528


# --- the tour seeds the extended month ------------------------------------------------------


def test_a_tour_reset_seeds_december_attendance(tmp_path):
    root = demo_workspace(tmp_path)
    shutil.copytree(REPO / "tour", root / "tour")
    lines: list[str] = []
    Tour(root, "submission", reset=True, out=lines.append).prepare([])
    assert any(TOUR_DIGEST in line and "2026-12-31" in line for line in lines)
    conn = sqlite3.connect(root / "data" / "hr_sandbox.db")
    try:
        last = conn.execute("SELECT MAX(work_date) FROM attendance").fetchone()[0]
        assert last == "2026-12-31"
    finally:
        conn.close()


# --- the December report reads like a real month --------------------------------------------


def test_the_december_report_has_no_data_gap_and_nothing_to_review(tmp_path):
    ws = make_workspace(tmp_path)
    seed_database(
        ws / "data" / "hr_sandbox.db",
        SeedPolicy.from_rules(load_rules(SHIPPED), attendance_last=TOUR_ATTENDANCE_LAST),
    )
    rules = ws / "rules" / "rules.yaml"
    rules.write_text(rules.read_text().replace('today: "2026-12-01"', 'today: "2027-01-01"', 1))
    done = run_cli(ws, "report", "--month", "2026-12")
    assert done.returncode == 0, done.stderr
    assert "report 2026-12: ready" in done.stdout
    state = sqlite3.connect(ws / "data" / "agent_state.db")
    try:
        md_path, partial = state.execute(
            "SELECT md_path, partial FROM reports WHERE month = '2026-12'"
        ).fetchone()
    finally:
        state.close()
    text = (ws / md_path).read_text()
    assert partial == 0
    assert "| Headcount | 24 |" in text
    assert "| Data gap days | 0 |" in text
    assert "| Days that need HR review | 0 |" in text
    assert "| E001 | Leadership | 2026-12-01 | 2026-12-31 | 22 | 22 | 0 | 0 | 0 |" in text
    assert "| E016 | Data | 2026-12-01 | 2026-12-31 | 22 | 21 | 1 | 0 | 0 |" in text
    assert "| E017 | Data | 2026-12-01 | 2026-12-31 | 22 | 17 | 5 | 0 | 0 |" in text
    assert LEFT + " was not employed in the month" in text


def test_without_the_extension_the_december_report_is_all_data_gaps(tmp_path):
    ws = make_workspace(tmp_path)
    rules = ws / "rules" / "rules.yaml"
    rules.write_text(rules.read_text().replace('today: "2026-12-01"', 'today: "2027-01-01"', 1))
    done = run_cli(ws, "report", "--month", "2026-12")
    assert done.returncode == 0, done.stderr
    state = sqlite3.connect(ws / "data" / "agent_state.db")
    try:
        (md_path,) = state.execute("SELECT md_path FROM reports WHERE month = '2026-12'").fetchone()
    finally:
        state.close()
    assert "| Data gap days | 522 |" in (ws / md_path).read_text()
