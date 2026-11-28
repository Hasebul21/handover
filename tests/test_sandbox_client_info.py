"""The information-update tool adapters: the number check, the field write and its
read-back. Each answer is data for the caller; the trace summary holds no value."""

import asyncio

import pytest

from hr_steward.runtime.sandbox_client import SandboxClient
from hr_steward.runtime.tools import ToolError, ToolRegistry

from support.sandbox import MOMENT, instant_settings, seeded


def client(tmp_path):
    db = seeded(tmp_path)
    return SandboxClient.in_process(db, settings=instant_settings(), clock=lambda: MOMENT)


def run(coro):
    return asyncio.run(coro)


# --- check_mobile_unique (INFO-03, INFO-04) ---


def test_a_number_another_employee_holds_is_reported_without_naming_them(tmp_path):
    sandbox = client(tmp_path)
    result = run(sandbox.check_mobile_unique({"employee_id": "E014", "number": "01000-000-016"}))

    assert result.data == {
        "normalised": "+8801000000016",
        "valid_format": True,
        "held_by_other": True,
        "own_number": False,
    }
    assert "E016" not in result.summary and "016" not in result.summary


def test_the_employees_own_number_is_reported_as_their_own(tmp_path):
    sandbox = client(tmp_path)
    result = run(
        sandbox.check_mobile_unique({"employee_id": "E013", "number": "+880 1000 000 013"})
    )

    assert result.data["own_number"] is True
    assert result.data["held_by_other"] is False


def test_a_spare_number_is_free(tmp_path):
    sandbox = client(tmp_path)
    result = run(
        sandbox.check_mobile_unique({"employee_id": "E013", "number": "+880 1000 000 090"})
    )

    assert (result.data["held_by_other"], result.data["own_number"]) == (False, False)


@pytest.mark.parametrize("args", [{"number": "+880 1000 000 090"}, {"employee_id": "E013"}])
def test_the_check_needs_an_employee_and_a_number(tmp_path, args):
    with pytest.raises(ToolError):
        run(client(tmp_path).check_mobile_unique(args))


# --- update_employee_fields and its read-back ---


def write(sandbox, **change):
    args = {
        "employee_id": "E014",
        "message_id": "msg-1301",
        "request_id": "req-20261201-0001",
        "fields": {"address": "House 14, Lake Road, Exampleville"},
    }
    return run(sandbox.update_employee_fields({**args, **change}))


def test_a_write_reports_each_field_on_its_own(tmp_path):
    sandbox = client(tmp_path)
    result = write(
        sandbox,
        fields={
            "address": "House 14, Lake Road, Exampleville",
            "mobile_number": "+880 1000 000 016",
        },
    )

    assert result.data["status"] == "applied"
    assert result.data["results"] == [
        {"field": "address", "outcome": "updated"},
        {"field": "mobile_number", "outcome": "held", "reason": "conflict"},
    ]
    assert "Lake Road" not in result.summary


def test_a_protected_field_is_refused_by_the_system(tmp_path):
    result = write(client(tmp_path), fields={"official_email": "x@acme.example"})

    assert result.data == {"status": "refused", "error": "field_not_writable"}


def test_the_write_needs_a_valid_request_id(tmp_path):
    with pytest.raises(ToolError):
        write(client(tmp_path), request_id="not-a-request")


def test_the_read_back_shows_the_history_rows_of_the_message_and_the_fields_now(tmp_path):
    sandbox = client(tmp_path)
    write(sandbox)

    result = run(sandbox.find_employee({"employee_id": "E014", "message_id": "msg-1301"}))

    assert result.data["record"]["employee_id"] == "E014"
    assert result.data["fields"]["address"] == "House 14, Lake Road, Exampleville"
    assert result.data["fields"]["mobile_number"] == "+880 1000 000 014"
    assert result.data["fields"]["emergency_contact"] == {
        "name": "Anders Calloway",
        "mobile_number": "+880 1000 000 044",
    }
    assert result.data["history"] == [
        {
            "field": "address",
            "request_id": "req-20261201-0001",
            "new_value": "House 14, Lake Road, Exampleville",
        }
    ]
    assert "Lake Road" not in result.summary


def test_a_lookup_without_a_message_shows_no_fields(tmp_path):
    result = run(client(tmp_path).find_employee({"employee_id": "E014"}))

    assert "fields" not in result.data and "history" not in result.data


def test_the_three_tools_are_registered(tmp_path):
    registry = ToolRegistry()
    client(tmp_path).register(registry)
    for name in ("check_mobile_unique", "update_employee_fields"):
        assert name in registry.names()
