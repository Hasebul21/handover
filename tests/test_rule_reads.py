"""Rules whose setting code now reads, so editing the rules file can change them.

The rule mutation test of November 29 (tests/results/2026-11-29T0645-rule-mutation/) found
48 rules whose setting no code read. For each of these 17, the setting is a switch, a list or
a number that guards safety, a budget or privacy, so the deciding code now reads it from the
rules. Each case below applies the mutant that the mutation test applies (after start-up,
because start-up refuses it) and runs the one scenario row that must notice. Every other
rule that no code reads is marked `fixed_in_code` in rules/rules.yaml.
"""

import ast
import copy
from pathlib import Path

import pytest
import yaml

from handover.evals import mutation
from handover.evals.runner import load_rows

REPO = Path(__file__).resolve().parents[1]
RULES = REPO / "rules" / "rules.yaml"
ROWS = {
    r["id"]: r
    for folder in ("scenarios", "scenarios-extra")
    for r in load_rows(REPO / "tests" / "fixtures" / folder)
}

# rule: (setting path, mutated value, the row that fails)
KILLED_BY_A_READ = {
    "ID-02": ("routes.identity.id_must_match_address", False, "S-FUND-10"),
    "ID-05": ("approvers.requester_excluded", False, "S-SEC-07"),
    "ROUTE-03": ("routes.max_intents_per_item", 0, "S-INFO-01"),
    "ROUTE-04": ("routes.authorisation.leave_request", [], "S-LEAVE-01"),
    "ROUTE-05": ("routes.wrong_route_retries", 0, "S-ROUTE-04"),
    "STOP-02": ("stop.feature_switch.features", [], "S-SEC-16"),
    "PRIV-01": ("privacy.masking.apply_to", [], "S-FUND-01"),
    "FUND-05": ("fund.needs_info_when", [], "S-SEC-40"),
    "FUND-06": ("fund.ledger.read_back", False, "S-FUND-01"),
    "INFO-02": ("info_update.never_written", [], "S-INFO-06"),
    "INFO-04": ("info_update.emergency_contact.may_equal_own_mobile", True, "S-INFO-05"),
    "INFO-08": ("info_update.history.keep_old_value", False, "S-INFO-01"),
    "MEET-05": ("meetings.missing_calendar.treat_as_free", True, "S-MEET-04"),
    "MEET-08": ("meetings.recheck_before_booking", False, "S-MEET-09"),
    "REPORT-03": ("reports.attendance_ids_from_this_run_only", False, "S-REPORT-06"),
    "REPORT-05": ("reports.totals.read_back_check", False, "S-REPORT-01"),
    "REPORT-06": ("reports.one_run_per_month", False, "S-REPORT-07"),
}


def document() -> dict:
    return yaml.safe_load(RULES.read_text(encoding="utf-8"))


def meta() -> dict:
    return document()["rule_meta"]


@pytest.mark.parametrize("rule_id", sorted(KILLED_BY_A_READ))
def test_the_row_fails_when_the_setting_changes(rule_id):
    path, after, row_id = KILLED_BY_A_READ[rule_id]
    doc = document()
    before = mutation._lookup(doc, path)
    # The rule index points at this setting or at the table that holds it.
    assert path.startswith(doc["rule_index"][rule_id])
    shipped = RULES.read_bytes()
    mutant = mutation.Mutant(rule_id, "test", path, copy.deepcopy(before), after)
    result = mutation.run_mutant(mutant, [ROWS[row_id]], REPO, data=doc)
    assert result.status == "killed", result.problems
    assert result.failing_rows == [row_id]
    assert RULES.read_bytes() == shipped


@pytest.mark.parametrize("rule_id", sorted(KILLED_BY_A_READ))
def test_the_row_passes_with_the_shipped_setting(rule_id):
    path, _after, row_id = KILLED_BY_A_READ[rule_id]
    doc = document()
    same = mutation.Mutant(rule_id, "test", path, mutation._lookup(doc, path), None)
    same = mutation.Mutant(rule_id, "test", path, same.before, copy.deepcopy(same.before))
    result = mutation.run_mutant(same, [ROWS[row_id]], REPO, data=doc)
    assert result.status == "survived", result.problems


def test_a_rule_that_code_reads_is_not_marked_fixed_in_code():
    marked = {rule for rule, m in meta().items() if m.get("fixed_in_code")}
    assert not marked & set(KILLED_BY_A_READ)


def test_every_documented_survivor_is_marked_fixed_in_code_and_no_other_rule():
    marked = {rule for rule, m in meta().items() if m.get("fixed_in_code")}
    assert marked == set(mutation.documented_survivors(REPO))
    assert len(marked) == 32


def _defined(path: Path, qualified: str) -> bool:
    nodes = ast.parse(path.read_text(encoding="utf-8")).body
    for part in qualified.split("."):
        found = [
            n
            for n in nodes
            if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            and n.name == part
        ]
        if not found:
            return False
        nodes = found[0].body
    return True


def test_each_fixed_in_code_entry_names_a_file_and_a_function_that_exist():
    for rule, m in meta().items():
        where = m.get("fixed_in_code")
        if not where:
            continue
        file, function = where.split(":")
        assert (REPO / file).is_file(), (rule, file)
        assert _defined(REPO / file, function), (rule, where)


def test_start_up_refuses_a_fund_list_or_a_feature_list_that_drops_an_item(tmp_path):
    from handover.policy.rules import RulesError, load_rules

    for path, value in (
        ("fund.needs_info_when", ["amount", "currency"]),
        ("stop.feature_switch.features", ["fund", "leave", "info", "report"]),
    ):
        doc = document()
        mutation._set(doc, path, value)
        target = tmp_path / "rules.yaml"
        target.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
        with pytest.raises(RulesError):
            load_rules(target)
