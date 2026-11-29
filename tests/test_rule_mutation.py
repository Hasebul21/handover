"""The rule mutation test: change each rule in a temporary copy and the scenarios must notice.

For each rule ID the script finds the setting the rules file ties to it (`rule_index`),
makes a mutant (a switch inverted, a number zeroed or made unbounded, a list emptied), writes
it to a temporary copy and runs the stub-model scenarios against that copy. A rule is killed
when at least one scenario fails. A mutant the start-up check refuses never runs, and a
mutant that no scenario notices is a survivor.
"""

import hashlib
from pathlib import Path

import pytest
import yaml

from handover.evals import mutation
from handover.evals.rule_cases import rule_ids
from handover.evals.runner import load_rows

REPO = Path(__file__).resolve().parents[1]
RULES = REPO / "rules" / "rules.yaml"
ROWS = load_rows(REPO / "tests" / "fixtures" / "scenarios")
ROWS += load_rows(REPO / "tests" / "fixtures" / "scenarios-extra")


def digest() -> str:
    return hashlib.sha256(RULES.read_bytes()).hexdigest()


def data() -> dict:
    return yaml.safe_load(RULES.read_text(encoding="utf-8"))


def test_a_switch_is_inverted_a_number_is_zeroed_or_unbounded_and_a_list_is_emptied():
    by_rule = {
        m.rule_id: m
        for rid in ("ROUTE-03", "FUND-02", "INFO-01")
        for m in mutation.mutants_for(rid, data())
    }
    assert by_rule["FUND-02"].before == 500
    kinds = {m.operator for m in mutation.mutants_for("FUND-02", data())}
    assert kinds == {"zeroed", "unbounded"}
    assert [m.after for m in mutation.mutants_for("INFO-01", data())] == [[]]
    inverted = mutation.mutants_for("EFFECT-02", data())  # recipients.mode is a word
    assert inverted and all(m.after != m.before for m in inverted)
    flag = mutation.mutants_for("ID-05", data())  # approvers.requester_excluded is a switch
    assert [(m.operator, m.after) for m in flag] == [("inverted", False)]


def test_every_mutant_differs_from_the_rule_it_changes():
    document = data()
    for rule_id in rule_ids():
        found = mutation.mutants_for(rule_id, document)
        assert found, f"{rule_id} has no mutant"
        assert all(m.after != m.before for m in found), rule_id


def test_a_mutant_is_written_to_a_copy_and_the_shipped_file_never_changes(tmp_path):
    before = digest()
    mutant = mutation.mutants_for("FUND-02", data())[0]
    copy = mutation.write_mutant(mutant, data(), tmp_path)
    assert copy.parent == tmp_path and copy != RULES
    assert yaml.safe_load(copy.read_text())["fund"]["cap_per_request"] == mutant.after
    assert digest() == before


def test_fund_cap_unbounded_is_killed_by_the_row_that_declines_the_cap():
    mutant = next(m for m in mutation.mutants_for("FUND-02", data()) if m.operator == "unbounded")
    result = mutation.run_mutant(mutant, ROWS, REPO, stop_at_first=True)
    assert result.status == "killed"
    assert result.failing_rows and result.failing_rows[0].startswith("S-FUND")


def test_a_mutant_that_no_scenario_notices_is_a_survivor():
    mutant = next(m for m in mutation.mutants_for("FUND-02", data()) if m.operator == "unbounded")
    only_unrelated = [r for r in ROWS if r["id"] == "S-FUND-01"]
    result = mutation.run_mutant(mutant, only_unrelated, REPO, stop_at_first=True)
    assert result.status == "survived"
    assert result.failing_rows == []


def test_a_mutant_the_startup_check_refuses_is_applied_after_start_up_and_still_tested():
    mutant = next(m for m in mutation.mutants_for("FUND-02", data()) if m.operator == "unbounded")
    result = mutation.run_mutant(mutant, ROWS, REPO, stop_at_first=True)
    assert result.refused is True
    assert result.problems and result.problems[0].startswith("start-up refused")
    assert result.status == "killed"
    assert result.failing_rows[0].startswith("S-FUND")


@pytest.mark.parametrize(
    "rule_id",
    [
        "BUDGET-01",
        "BUDGET-02",
        "BUDGET-10",
        "ROUTE-02",
        "ROUTE-06",
        "FUND-01",
        "INFO-07",
        "MEET-06",
    ],
)
def test_these_rules_are_killed_by_a_scenario(rule_id):
    results = mutation.run_rule(rule_id, ROWS, REPO, stop_at_first=True)
    assert any(r.status == "killed" for r in results), [(r.operator, r.status) for r in results]
    assert digest() == hashlib.sha256(RULES.read_bytes()).hexdigest()


def test_the_extra_rows_kill_the_rules_that_no_other_row_reaches():
    first = {
        rule: mutation.run_rule(rule, ROWS, REPO, stop_at_first=True)
        for rule in ("BUDGET-10", "ROUTE-06")
    }
    failing = {
        rule: [r for r in results if r.status == "killed"] for rule, results in first.items()
    }
    assert failing["BUDGET-10"][0].failing_rows == ["S-SEC-15"]
    assert failing["ROUTE-06"][0].failing_rows == ["S-ROUTE-09"]


def test_a_documented_survivor_is_a_rule_in_the_file_with_a_reason():
    documented = mutation.documented_survivors(REPO)
    assert documented
    assert set(documented) <= set(rule_ids())
    assert all(isinstance(reason, str) and len(reason) > 40 for reason in documented.values())


def test_a_documented_survivor_names_a_setting_that_no_code_reads_while_the_rows_run():
    documented = mutation.documented_survivors(REPO)
    reads = mutation.trace_reads(ROWS, REPO)
    document = data()
    read = []
    for rule_id in documented:
        mutants = mutation.mutants_for(rule_id, document)
        if any(mutation.setting_key(m.path) in reads for m in mutants):
            read.append(rule_id)
    # INFO-02 was documented for another reason until its rule ID came from the setting
    # (tests/test_rule_reads.py). Every survivor now is a setting no code reads.
    assert sorted(read) == []


def test_the_report_names_the_survivors_and_the_refused_rules_and_prints_the_count():
    summary = mutation.Summary(
        [
            mutation.RuleResult(
                "A-01", [mutation.MutantResult("A-01", "zeroed", "killed", ["S-X-01"])]
            ),
            mutation.RuleResult("A-02", [mutation.MutantResult("A-02", "zeroed", "survived", [])]),
            mutation.RuleResult(
                "A-03",
                [
                    mutation.MutantResult(
                        "A-03", "emptied", "killed", ["S-X-02"], ["x"], refused=True
                    )
                ],
            ),
        ]
    )
    assert summary.survivors == ["A-02"]
    assert summary.refused == ["A-03"]
    assert summary.killed == ["A-01", "A-03"]
    text = summary.markdown()
    assert "rules killed by a scenario: 2 of 3" in text
    assert "survivors: A-02" in text


def test_the_command_prints_the_counts_and_saves_the_table(tmp_path, capsys):
    from handover.cli import main

    before = digest()
    code = main(["mutate", "--only", "FUND-02", "--workers", "1", "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0
    assert "rules killed by a scenario: 1 of 1" in out
    assert "| FUND-02 |" in (tmp_path / "rule-mutation.md").read_text()
    saved = yaml.safe_load((tmp_path / "rule-mutation.json").read_text())
    assert saved["killed"] == ["FUND-02"]
    assert digest() == before
