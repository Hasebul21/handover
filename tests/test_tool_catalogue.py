"""The tool catalogue: every tool and its effect class, declared in code (EFFECT-01)."""

import pytest

from handover.runtime.tools import CATALOGUE, Effect, ToolRegistry

from support.fakes import FakeTool

FORBIDDEN_PARTS = ("delete", "erase", "remove", "purge", "wipe")

READS = [
    "list_employees",
    "find_employee",
    "get_leave_balance",
    "get_fund_balance",
    "get_leave_records",
    "check_mobile_unique",
    "read_attendance",
    "find_team_members",
    "read_calendar",
    "find_common_slot",
    "get_event",
    "read_report",
    # Step 4: the read-backs of a sent message and a saved case.
    "read_message",
    "read_case",
    # RECON-01: the nightly reconciliation reads the books.
    "read_fund_books",
    "read_leave_books",
]
WRITES = [
    "append_fund_ledger",
    "record_leave_approval",
    "update_employee_fields",
    "generate_report",
    "book_event",
    "save_case",
    "send_message",
    # RECON-01: a later night's finding is added to the case already open for the record.
    "extend_case",
]


def test_the_catalogue_holds_exactly_the_24_tools_of_the_design():
    assert sorted(CATALOGUE) == sorted(READS + WRITES)
    assert len(CATALOGUE) == 24


def test_effect_classes_match_the_design():
    assert {n for n, e in CATALOGUE.items() if e is Effect.READ} == set(READS)
    assert {n for n, e in CATALOGUE.items() if e is Effect.REVERSIBLE_WRITE} == set(WRITES)


def test_no_tool_in_the_catalogue_is_irreversible():
    assert Effect.IRREVERSIBLE not in set(CATALOGUE.values())


def test_no_tool_name_holds_a_forbidden_part():
    bad = [n for n in CATALOGUE for part in FORBIDDEN_PARTS if part in n]
    assert bad == []


def test_the_catalogue_cannot_be_edited_at_run_time():
    with pytest.raises(TypeError):
        CATALOGUE["delete_employee"] = Effect.IRREVERSIBLE  # type: ignore[index]


def test_registering_a_catalogue_tool_with_the_wrong_effect_class_fails():
    registry = ToolRegistry()
    with pytest.raises(ValueError, match="append_fund_ledger"):
        registry.register("append_fund_ledger", Effect.READ, FakeTool())
    assert "append_fund_ledger" not in registry


def test_registering_a_catalogue_tool_with_its_declared_class_works():
    registry = ToolRegistry()
    spec = registry.register("append_fund_ledger", Effect.REVERSIBLE_WRITE, FakeTool())
    assert spec.effect is Effect.REVERSIBLE_WRITE


def test_register_declared_takes_the_effect_class_from_the_catalogue():
    registry = ToolRegistry()
    spec = registry.register_declared("get_leave_balance", FakeTool())
    assert spec.effect is Effect.READ
    assert registry.get("get_leave_balance") is spec


def test_register_declared_refuses_a_tool_the_catalogue_does_not_know():
    registry = ToolRegistry()
    with pytest.raises(KeyError, match="erase_employee_record"):
        registry.register_declared("erase_employee_record", FakeTool())
    assert registry.names() == []


def test_a_name_outside_the_catalogue_still_registers_for_tests():
    registry = ToolRegistry()
    registry.register("fake_tool", Effect.READ, FakeTool())
    assert registry.names() == ["fake_tool"]
