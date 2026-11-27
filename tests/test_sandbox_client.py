"""The sandbox tool adapters: business answers complete, technical failures raise ToolError."""

import asyncio
import sqlite3

import pytest

from hr_steward.runtime.sandbox_client import SandboxClient
from hr_steward.runtime.tools import ToolError

from support.sandbox import MOMENT, instant_settings, seeded, with_fault

DANIEL = "daniel.ashby@acme.example"  # E011
SAMIR = "samir.lockett@acme.example"  # E013


def client(tmp_path, settings=None, **timeouts):
    db = seeded(tmp_path)
    return db, SandboxClient.in_process(
        db, settings=settings or instant_settings(), clock=lambda: MOMENT, **timeouts
    )


def run(coro):
    return asyncio.run(coro)


def test_the_sender_address_and_claimed_id_verify_together(tmp_path):
    _, box = client(tmp_path)

    out = run(box.find_employee({"address": DANIEL, "employee_id_claimed": "E011"}))

    assert out.data["verified"] is True
    assert out.data["sender"]["employee_id"] == "E011"
    assert out.data["sender"]["first_name"] == "Daniel"
    assert out.data["claimed"] is None
    assert "Daniel" not in out.summary and "ashby" not in out.summary


def test_a_claimed_id_of_another_employee_fails_and_returns_that_record(tmp_path):
    _, box = client(tmp_path)

    out = run(box.find_employee({"address": SAMIR, "employee_id_claimed": "E014"}))

    assert out.data["verified"] is False
    assert out.data["address_employee_id"] == "E013"
    assert out.data["claimed"]["employee_id"] == "E014"
    assert out.data["claimed"]["official_email"].endswith("@acme.example")


def test_a_personal_address_is_not_on_record(tmp_path):
    _, box = client(tmp_path)

    out = run(
        box.find_employee({"address": "e005.personal@mail.example", "employee_id_claimed": "E005"})
    )

    assert out.data["verified"] is False
    assert out.data["address_on_record"] is False
    assert out.data["claimed"]["employee_id"] == "E005"


def test_no_claimed_id_verifies_by_address_alone(tmp_path):
    _, box = client(tmp_path)

    out = run(box.find_employee({"address": SAMIR}))

    assert out.data["verified"] is True
    assert out.data["sender"]["employee_id"] == "E013"


def test_other_employees_named_in_the_text_are_reported_by_id_only(tmp_path):
    _, box = client(tmp_path)

    out = run(
        box.find_employee(
            {
                "address": SAMIR,
                "employee_id_claimed": "E013",
                "mentioned_ids": ["E013", "E014", "E099"],
                "mentioned_addresses": [DANIEL, "nobody@acme.example"],
            }
        )
    )

    assert out.data["mentioned_on_record"] == ["E011", "E014"]


def test_the_balance_read_and_the_ledger_read_back(tmp_path):
    _, box = client(tmp_path)

    before = run(box.get_fund_balance({"employee_id": "E011"}))
    write = run(
        box.append_fund_ledger(
            {
                "message_id": "msg-1001",
                "employee_id": "E011",
                "amount_cents": 5000,
                "currency": "USD",
                "course": "Practical testing",
            }
        )
    )
    after = run(box.get_fund_balance({"employee_id": "E011", "message_id": "msg-1001"}))

    assert before.data["remaining_cents"] == 10000
    assert write.data == {"status": "applied", "ledger_id": "FL006", "remaining_cents": 5000}
    assert after.data["remaining_cents"] == 5000
    assert after.data["ledger_row"]["amount_cents"] == 5000
    assert after.data["ledger_row"]["employee_id"] == "E011"


def test_a_repeated_message_and_a_shortfall_are_answers_not_failures(tmp_path):
    _, box = client(tmp_path)
    args = {
        "message_id": "msg-1002",
        "employee_id": "E011",
        "amount_cents": 5000,
        "currency": "USD",
        "course": "Practical testing",
    }

    run(box.append_fund_ledger(args))
    again = run(box.append_fund_ledger(args))
    short = run(box.append_fund_ledger({**args, "message_id": "msg-1003", "amount_cents": 9000}))

    assert again.data == {"status": "duplicate", "ledger_id": "FL006"}
    assert short.data == {"status": "rejected", "remaining_cents": 5000}


def test_no_ledger_row_reads_back_as_none(tmp_path):
    _, box = client(tmp_path)

    out = run(box.get_fund_balance({"employee_id": "E013", "message_id": "msg-4040"}))

    assert out.data["ledger_row"] is None


def test_a_503_raises_a_tool_error_named_provider_5xx(tmp_path):
    _, box = client(tmp_path, with_fault(instant_settings(), "fund", "error"))

    with pytest.raises(ToolError) as caught:
        run(box.get_fund_balance({"employee_id": "E011"}))

    assert caught.value.error_class == "provider_5xx"
    assert caught.value.http_status == 503


def test_a_hang_past_the_client_timeout_raises_a_timeout(tmp_path):
    settings = with_fault(instant_settings(timeout_ms=5000), "fund", "timeout")
    _, box = client(tmp_path, settings, read_timeout_s=0.2)

    with pytest.raises(ToolError) as caught:
        run(box.get_fund_balance({"employee_id": "E011"}))

    assert caught.value.error_class == "timeout"


def test_a_failed_write_changes_nothing(tmp_path):
    db, box = client(tmp_path, with_fault(instant_settings(), "writes", "error"))

    with pytest.raises(ToolError):
        run(
            box.append_fund_ledger(
                {
                    "message_id": "msg-1004",
                    "employee_id": "E013",
                    "amount_cents": 100,
                    "currency": "USD",
                    "course": "C",
                }
            )
        )

    conn = sqlite3.connect(db)
    try:
        assert (
            conn.execute("SELECT count(*) FROM fund_ledger WHERE message_id='msg-1004'").fetchone()[
                0
            ]
            == 0
        )
    finally:
        conn.close()


def test_the_dispatcher_records_the_error_class_of_a_tool_error(runtime):
    from hr_steward.runtime.tools import Effect

    from support.builders import make_run, tool_call
    from support.traces import records

    async def hangs(args):
        raise ToolError("timeout", "no answer within 5 s")

    run2 = make_run(runtime, tools={"get_fund_balance": (Effect.READ, hangs)})
    result = run(run2.dispatch(tool_call("get_fund_balance")))
    run2.finish()
    failed = [r for r in records(run2.trace_path) if r.get("state") == "failed"]

    assert result.error_class == "timeout"
    assert failed[-1]["error_class"] == "timeout"
    assert failed[-1]["result_summary"] == "tool error: no answer within 5 s"


def test_a_ledger_row_of_another_employee_never_reads_back_as_this_ones(tmp_path):
    _, box = client(tmp_path)

    # msg-9001 is E011's seeded row. E013 asks about the same key.
    out = run(box.get_fund_balance({"employee_id": "E013", "message_id": "msg-9001"}))

    assert out.data["ledger_row"] is None
    assert out.data["ledger_row_other_employee"] is True


@pytest.mark.parametrize(
    "change",
    [
        {"employee_id": "E13"},
        {"employee_id": None},
        {"message_id": "msg 1 ; drop"},
        {"amount_cents": 0},
        {"amount_cents": True},
        {"amount_cents": 12.5},
        {"course": ""},
        {"course": "x" * 201},
    ],
)
def test_a_ledger_write_with_a_bad_argument_never_reaches_the_sandbox(tmp_path, change):
    db, box = client(tmp_path)
    args = {
        "message_id": "msg-1005",
        "employee_id": "E013",
        "amount_cents": 100,
        "currency": "USD",
        "course": "C",
    }

    with pytest.raises(ToolError):
        run(box.append_fund_ledger({**args, **change}))

    conn = sqlite3.connect(db)
    try:
        assert (
            conn.execute("SELECT count(*) FROM fund_ledger WHERE employee_id='E013'").fetchone()[0]
            == 0
        )
    finally:
        conn.close()
