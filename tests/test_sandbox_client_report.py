"""The report's tool adapters: the employee list, attendance reads and leave records for many
employees in one call. A fault can be limited to some employees, so one batch of reads can
time out while the others answer."""

import asyncio

import pytest

from hr_steward.runtime.sandbox_client import SANDBOX_TOOLS, SandboxClient
from hr_steward.runtime.tools import ToolError, ToolRegistry
from hr_steward.sandbox.settings import SandboxSettings, SettingsError

from support.sandbox import MOMENT, instant_settings, seeded

NOV = {"start": "2026-11-01", "end": "2026-11-30"}


def client(tmp_path, settings=None, **timeouts):
    db = seeded(tmp_path)
    return SandboxClient.in_process(
        db, settings=settings or instant_settings(), clock=lambda: MOMENT, **timeouts
    )


def run(coro):
    return asyncio.run(coro)


def test_the_report_tools_are_registered(tmp_path):
    registry = ToolRegistry()
    client(tmp_path).register(registry)
    for name in ("list_employees", "read_attendance", "get_leave_records"):
        assert name in registry.names()
        assert name in SANDBOX_TOOLS


def test_the_employee_list_gives_ids_dates_and_teams_only(tmp_path):
    result = run(client(tmp_path).list_employees({}))
    people = result.data["employees"]
    assert [p["employee_id"] for p in people] == [f"E{n:03d}" for n in range(1, 26)]
    e008 = next(p for p in people if p["employee_id"] == "E008")
    e009 = next(p for p in people if p["employee_id"] == "E009")
    assert e008["start_date"] == "2026-11-12" and e009["end_date"] == "2026-11-20"
    assert e008["team"] == "Platform"
    assert set(e008) == {"employee_id", "start_date", "end_date", "team"}
    assert result.summary == "25 employees"


def test_an_attendance_read_gives_the_rows_of_one_employee_in_the_range(tmp_path):
    result = run(client(tmp_path).read_attendance({"employee_id": "E019", **NOV}))
    days = [r["work_date"] for r in result.data["rows"]]
    assert "2026-11-09" not in days and "2026-11-10" not in days
    assert len(days) == 18  # 20 working days in November less the two gaps
    assert result.data["employee_id"] == "E019"
    assert result.summary == "18 attendance rows"


def test_two_rows_on_one_day_both_come_back(tmp_path):
    result = run(client(tmp_path).read_attendance({"employee_id": "E020", **NOV}))
    statuses = sorted(r["status"] for r in result.data["rows"] if r["work_date"] == "2026-11-11")
    assert statuses == ["absent", "present"]


@pytest.mark.parametrize(
    "args",
    [
        {"employee_id": "E019", "start": "2026-11-01"},
        {"employee_id": "E019", "start": "01/11/2026", "end": "2026-11-30"},
        {"employee_id": "E19", **NOV},
        {"employee_id": "E019", "start": "2026-11-30", "end": "2026-11-01"},
    ],
)
def test_a_read_with_a_bad_id_or_range_is_refused_by_the_adapter(tmp_path, args):
    with pytest.raises(ToolError):
        run(client(tmp_path).read_attendance(args))


def test_leave_records_for_many_employees_come_back_in_one_call(tmp_path):
    ids = [f"E{n:03d}" for n in range(1, 26)]
    result = run(
        client(tmp_path).get_leave_records({"employee_ids": ids, "status": "approved", **NOV})
    )
    assert [(r["employee_id"], r["leave_id"]) for r in result.data["records"]] == [
        ("E004", "LR001")
    ]


def test_leave_records_need_one_id_or_a_list_of_ids(tmp_path):
    box = client(tmp_path)
    with pytest.raises(ToolError):
        run(box.get_leave_records({"employee_ids": [], **NOV}))
    with pytest.raises(ToolError):
        run(box.get_leave_records({"employee_ids": ["E001", "nope"], **NOV}))
    with pytest.raises(ToolError):
        run(box.get_leave_records({"employee_ids": ["E001"] * 51, **NOV}))


def test_a_fault_can_be_limited_to_some_employees(tmp_path):
    settings = instant_settings().with_changes(
        timeout_ms=2000,
        groups={"attendance": {"latency_ms": 0, "fault": "timeout", "employee_ids": ["E011"]}},
    )
    box = client(tmp_path, settings, read_timeout_s=0.2)
    with pytest.raises(ToolError) as caught:
        run(box.read_attendance({"employee_id": "E011", **NOV}))
    assert caught.value.error_class == "timeout"
    assert len(run(box.read_attendance({"employee_id": "E012", **NOV})).data["rows"]) == 20


def test_a_fault_list_holds_employee_ids_only():
    with pytest.raises(SettingsError):
        SandboxSettings().with_changes(
            groups={"attendance": {"latency_ms": 0, "fault": "timeout", "employee_ids": ["x"]}}
        )
