"""Remote work days in the sandbox (decision 30): a `work_mode` column on attendance.

Platform team members (T2) work remotely on Fridays. A remote day is a present day, so no
row count changes and the monthly report counts it as present. The agent's attendance read
does not return the column, so nothing the agent sees changes.
"""

import sqlite3
from datetime import date

import pytest

from hr_steward.sandbox.seed import seed_database

PLATFORM = {"E006", "E007", "E008", "E009", "E010"}


@pytest.fixture(scope="module")
def conn(tmp_path_factory):
    path = tmp_path_factory.mktemp("work-mode") / "hr_sandbox.db"
    seed_database(path)
    connection = sqlite3.connect(path)
    yield connection
    connection.close()


def test_every_attendance_row_has_a_work_mode(conn):
    modes = {row[0] for row in conn.execute("SELECT DISTINCT work_mode FROM attendance")}
    assert modes == {"office", "remote"}


def test_platform_members_are_remote_on_fridays_only(conn):
    rows = conn.execute(
        "SELECT employee_id, work_date, status FROM attendance WHERE work_mode = 'remote'"
    ).fetchall()
    assert rows, "the seed must hold remote days"
    for employee_id, work_date, status in rows:
        assert employee_id in PLATFORM
        assert date.fromisoformat(work_date).weekday() == 4
        assert status == "present", "a remote day counts as present"


def test_every_present_platform_friday_is_remote(conn):
    rows = conn.execute(
        "SELECT employee_id, work_date, work_mode FROM attendance WHERE status = 'present'"
    ).fetchall()
    for employee_id, work_date, mode in rows:
        friday = date.fromisoformat(work_date).weekday() == 4
        expected = "remote" if employee_id in PLATFORM and friday else "office"
        assert mode == expected, (employee_id, work_date)


def test_row_counts_do_not_change(conn):
    # One row per working day per employee, plus the cast rows: the count the seed had
    # before the column was added.
    assert conn.execute("SELECT count(*) FROM attendance").fetchone()[0] == 1014


def test_the_agent_attendance_read_does_not_return_the_column(tmp_path):
    from fastapi.testclient import TestClient

    from hr_steward.sandbox.service import create_app
    from hr_steward.sandbox.settings import SandboxSettings

    db = tmp_path / "hr_sandbox.db"
    seed_database(db)
    settings = SandboxSettings().with_changes(
        groups={g: {"latency_ms": 0} for g in SandboxSettings().groups}
    )
    with TestClient(create_app(db, settings)) as box:
        reply = box.get(
            "/v1/attendance",
            params={"employee_id": "E006", "start": "2026-11-06", "end": "2026-11-06"},
        )
    assert reply.status_code == 200
    assert all("work_mode" not in row for row in reply.json()["rows"])
