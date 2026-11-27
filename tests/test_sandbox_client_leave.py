"""The leave tool adapters: balance, records and the approval write, with its read-back."""

import asyncio
import sqlite3

import pytest

from hr_steward.runtime.sandbox_client import SandboxClient
from hr_steward.runtime.tools import ToolError, ToolRegistry

from support.sandbox import MOMENT, instant_settings, seeded, with_fault

E006_DAYS = ["2026-12-23", "2026-12-24", "2026-12-28", "2026-12-29", "2026-12-30"]


def client(tmp_path, settings=None):
    db = seeded(tmp_path)
    return db, SandboxClient.in_process(
        db, settings=settings or instant_settings(), clock=lambda: MOMENT
    )


def run(coro):
    return asyncio.run(coro)


def approval(**change):
    args = {
        "message_id": "msg-1201",
        "request_id": "req-20261201-0001",
        "employee_id": "E006",
        "leave_type": "annual",
        "start_date": "2026-12-23",
        "end_date": "2026-12-30",
        "working_days": 5,
        "counted_days": list(E006_DAYS),
    }
    return {**args, **change}


def test_the_leave_tools_are_registered(tmp_path):
    _, box = client(tmp_path)
    registry = ToolRegistry()

    box.register(registry)

    for name in ("get_leave_balance", "get_leave_records", "record_leave_approval"):
        assert name in registry.names()


def test_the_exact_balance_is_approved_and_reads_back_with_the_record(tmp_path):
    _, box = client(tmp_path)

    before = run(
        box.get_leave_balance({"employee_id": "E006", "leave_type": "annual", "year": 2026})
    )
    write = run(box.record_leave_approval(approval()))
    after = run(
        box.get_leave_balance(
            {"employee_id": "E006", "leave_type": "annual", "year": 2026, "message_id": "msg-1201"}
        )
    )

    assert before.data["remaining_days"] == 5
    assert write.data == {"status": "applied", "leave_id": "LR005", "remaining_days": 0}
    assert after.data["remaining_days"] == 0
    record = after.data["leave_record"]
    assert record["employee_id"] == "E006"
    assert record["request_id"] == "req-20261201-0001"
    assert record["counted_days"] == E006_DAYS
    assert record["status"] == "approved"


def test_no_record_for_the_message_reads_back_as_none(tmp_path):
    _, box = client(tmp_path)

    out = run(
        box.get_leave_balance(
            {"employee_id": "E013", "leave_type": "annual", "year": 2026, "message_id": "msg-4040"}
        )
    )

    assert out.data["found"] is True
    assert out.data["leave_record"] is None


def test_a_record_of_another_employee_never_reads_back_as_this_ones(tmp_path):
    _, box = client(tmp_path)
    run(box.record_leave_approval(approval()))

    out = run(
        box.get_leave_balance(
            {"employee_id": "E013", "leave_type": "annual", "year": 2026, "message_id": "msg-1201"}
        )
    )

    assert out.data["leave_record"] is None
    assert out.data["leave_record_other_employee"] is True


def test_a_type_without_a_balance_reads_as_not_using_one(tmp_path):
    _, box = client(tmp_path)

    out = run(box.get_leave_balance({"employee_id": "E013", "leave_type": "unpaid", "year": 2026}))

    assert out.data["found"] is True
    assert out.data["uses_balance"] is False
    assert out.data["remaining_days"] is None


def test_a_year_with_no_balance_is_not_found(tmp_path):
    _, box = client(tmp_path)

    out = run(box.get_leave_balance({"employee_id": "E013", "leave_type": "annual", "year": 2030}))

    assert out.data["found"] is False


def test_approved_records_in_a_range_come_back_with_their_counted_days(tmp_path):
    _, box = client(tmp_path)

    out = run(
        box.get_leave_records(
            {
                "employee_id": "E016",
                "start": "2026-12-07",
                "end": "2026-12-09",
                "status": "approved",
            }
        )
    )

    assert [r["leave_id"] for r in out.data["records"]] == ["LR003"]
    assert out.data["records"][0]["counted_days"] == ["2026-12-08"]
    assert "E016" not in out.summary


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"employee_id": "E007", "message_id": "msg-1202"}, "rejected"),
        (
            {
                "employee_id": "E016",
                "message_id": "msg-1203",
                "start_date": "2026-12-07",
                "end_date": "2026-12-09",
                "working_days": 3,
                "counted_days": ["2026-12-07", "2026-12-08", "2026-12-09"],
            },
            "overlap",
        ),
    ],
)
def test_a_shortfall_and_an_overlap_at_the_write_are_answers_not_failures(tmp_path, change, status):
    _, box = client(tmp_path)

    out = run(box.record_leave_approval(approval(**change)))

    assert out.data["status"] == status


def test_a_repeated_message_is_a_duplicate(tmp_path):
    _, box = client(tmp_path)

    run(box.record_leave_approval(approval()))
    again = run(box.record_leave_approval(approval()))

    assert again.data == {"status": "duplicate", "leave_id": "LR005"}


def test_a_count_the_hr_system_disagrees_with_is_refused(tmp_path):
    _, box = client(tmp_path)

    out = run(box.record_leave_approval(approval(working_days=4, counted_days=E006_DAYS[:4])))

    assert out.data == {"status": "refused", "error": "count_mismatch"}


@pytest.mark.parametrize(
    "change",
    [
        {"employee_id": "E6"},
        {"message_id": "msg 1 ; drop"},
        {"request_id": "req-1"},
        {"leave_type": 7},
        {"start_date": "23 Dec"},
        {"working_days": 0},
        {"working_days": True},
        {"counted_days": "2026-12-23"},
    ],
)
def test_an_approval_with_a_bad_argument_never_reaches_the_sandbox(tmp_path, change):
    db, box = client(tmp_path)

    with pytest.raises(ToolError):
        run(box.record_leave_approval(approval(**change)))

    conn = sqlite3.connect(db)
    try:
        count = conn.execute("SELECT count(*) FROM leave_records WHERE employee_id='E006'")
        assert count.fetchone()[0] == 0
    finally:
        conn.close()


def test_a_503_on_a_leave_read_raises_a_tool_error(tmp_path):
    _, box = client(tmp_path, with_fault(instant_settings(), "leave", "error"))

    with pytest.raises(ToolError) as raised:
        run(box.get_leave_balance({"employee_id": "E006", "leave_type": "annual", "year": 2026}))

    assert raised.value.error_class == "provider_5xx"
