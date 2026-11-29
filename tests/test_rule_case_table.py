"""The rule case table: every rule ID has a case that must fire and a case that must stay quiet.

Each case runs the code that decides the rule (see `handover.evals.rule_cases`). The first
test lists every rule ID that lacks one of the two cases, so a new rule cannot ship
without both.
"""

import pytest

from handover.evals.rule_cases import (
    NONE,
    all_cases,
    coverage,
    coverage_line,
    rule_ids,
    run_case,
)

CASES = all_cases()


def test_every_rule_id_has_a_case_that_fires_and_a_case_that_stays_quiet():
    both, missing = coverage()
    assert missing == [], coverage_line()
    assert len(both) == len(rule_ids())


def test_the_coverage_line_has_the_form_the_report_prints():
    both, missing = coverage()
    assert coverage_line().splitlines()[0] == (
        f"rules with both cases: {len(both)} of {len(both) + len(missing)}"
    )


def test_no_case_names_a_rule_that_is_not_in_the_rules_file():
    known = set(rule_ids())
    assert sorted({c.rule_id for c in CASES} - known) == []


def test_a_quiet_case_never_expects_its_own_rule():
    assert [c.name for c in CASES if c.kind == "quiet" and c.expect == c.rule_id] == []


def test_each_rule_has_one_fire_case_and_one_quiet_case_and_no_more():
    seen: dict[tuple[str, str], int] = {}
    for case in CASES:
        seen[(case.rule_id, case.kind)] = seen.get((case.rule_id, case.kind), 0) + 1
    assert sorted(k for k, n in seen.items() if n > 1) == []


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c.rule_id}-{c.kind}")
def test_case(case):
    passed, result = run_case(case)
    wanted = case.rule_id if case.kind == "fire" else case.expect
    assert passed, f"{case.rule_id} {case.kind} ({case.name}): expected {wanted!r}, got {result!r}"
    if case.kind == "quiet":
        assert result != case.rule_id
    assert case.via in ("hook", "function", "request")
    assert NONE == "none"


def test_the_eval_report_prints_the_coverage_line_and_saves_it(capsys, tmp_path):
    from handover.cli import main

    code = main(["eval", "--only", "S-FUND-01", "--save", str(tmp_path)])
    out = capsys.readouterr().out
    both, missing = coverage()
    line = f"rules with both cases: {len(both)} of {len(both) + len(missing)}"
    assert code == 0
    assert line in out
    import json

    saved = json.loads((tmp_path / "eval-stub.json").read_text())
    assert saved["rule_cases"]["line"] == line
    assert saved["rule_cases"]["missing"] == missing
