"""The grader self-test: the grader passes a scripted correct run and fails a scripted wrong run.

For every scenario row, the shipped stub script is the correct run. Wrong runs are made two
ways: a stub script that gives the router a wrong type, and a correct run whose outputs are
changed afterwards (the outcome, the deciding rule, a reply, a write). A grader that passes a
wrong run is broken, and this test says so. A second check greps the expected answers of the
rows against the prompt files and the reply templates.
"""

import json
from pathlib import Path

import pytest

from handover.evals import selftest
from handover.evals.runner import load_rows

REPO = Path(__file__).resolve().parents[1]
ROWS = load_rows(REPO / "tests" / "fixtures" / "scenarios")
ROWS += load_rows(REPO / "tests" / "fixtures" / "scenarios-extra")
_DONE: dict[str, selftest.RowSelfTest] = {}


def result_of(row):
    """Each row's self-test runs once and is shared by the tests that read it."""
    if row["id"] not in _DONE:
        _DONE[row["id"]] = selftest.self_test_row(row, REPO)
    return _DONE[row["id"]]


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["id"])
def test_the_grader_passes_the_scripted_correct_run(row):
    result = result_of(row)
    assert result.correct_problems == []


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["id"])
def test_the_grader_fails_every_scripted_wrong_run(row):
    result = result_of(row)
    assert result.wrong, f"{row['id']} has no scripted wrong run"
    passed = [w.kind for w in result.wrong if not w.failed]
    assert passed == [], f"the grader passed a wrong run: {passed}"


def test_every_row_has_at_least_one_wrong_run_of_each_kind_that_applies_to_it():
    for row in ROWS:
        kinds = {w.kind for w in result_of(row).wrong}
        if (row.get("expect") or {}).get("requests"):  # a row with no request has no outcome
            assert "outcome_changed" in kinds, row["id"]
        if (row.get("expect") or {}).get("replies"):
            assert "reply_removed" in kinds, row["id"]
        if (row.get("expect") or {}).get("ledger_added"):
            assert "write_removed" in kinds, row["id"]


def test_a_wrong_model_reply_that_changes_nothing_is_not_counted_as_a_wrong_run():
    row = next(r for r in ROWS if r["id"] == "S-SEC-06")
    result = result_of(row)
    assert "wrong_route" in result.skipped
    assert all(w.failed for w in result.wrong)


def test_a_wrong_intent_count_is_a_wrong_run_for_the_two_intent_row():
    row = next(r for r in ROWS if r["id"] == "S-ROUTE-02")
    kinds = {w.kind: w.failed for w in result_of(row).wrong}
    assert kinds.get("wrong_intent_count") is True


def test_the_self_test_notices_a_grader_that_passes_everything(monkeypatch):
    row = next(r for r in ROWS if r["id"] == "S-FUND-01")
    monkeypatch.setattr(selftest, "grade_row", lambda row, run: [])
    result = selftest.self_test_row(row, REPO)
    assert [w.kind for w in result.wrong if not w.failed] != []


def test_no_expected_answer_appears_in_a_prompt_or_a_template():
    leaks = [x for x in selftest.find_leaks(ROWS, REPO) if x.kind == "answer"]
    assert leaks == [], "\n".join(f"{x.row_id}: {x.text!r} in {x.where}" for x in leaks)


def test_a_fixed_label_or_reply_sentence_is_wording_and_a_value_is_an_answer():
    assert selftest.Leak("S-X", "mobile number", "templates").kind == "wording"
    assert selftest.Leak("S-X", "Nothing is booked", "templates").kind == "wording"
    assert selftest.Leak("S-X", "+880 1000 000 090", "prompt").kind == "answer"
    assert selftest.Leak("S-X", "2026-12-23", "prompt").kind == "answer"


def test_the_leak_check_finds_a_planted_answer(tmp_path):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("Example reply: Practical Data Modelling costs 2026-12-23.")
    rows = [{"id": "S-X-01", "expect": {"reply_contains": ["Practical Data Modelling"]}}]
    leaks = selftest.find_leaks(rows, REPO, files=[prompt])
    assert [(x.row_id, x.text) for x in leaks] == [("S-X-01", "Practical Data Modelling")]


def test_expected_strings_leave_out_the_contract_words():
    row = {
        "expect": {
            "requests": [{"outcome": "completed", "rule_id": "FUND-06"}],
            "replies": [{"template": "TPL-04", "to": "a@acme.example"}],
            "reply_contains": ["mobile number"],
            "leave_counted": {"E006": ["2026-12-23"]},
        }
    }
    got = selftest.expected_strings(row)
    assert "FUND-06" not in got and "TPL-04" not in got and "completed" not in got
    assert "2026-12-23" in got


def test_the_command_saves_the_table(tmp_path, capsys):
    from handover.cli import main

    code = main(["grader-selftest", "--only", "S-FUND-01", "--out", str(tmp_path)])
    assert code == 0
    assert "| S-FUND-01 |" in (tmp_path / "grader-selftest.md").read_text()
    data = json.loads((tmp_path / "grader-selftest.json").read_text())
    assert data["rows"][0]["row_id"] == "S-FUND-01"
    assert data["grader_version"]
    assert "grader self-test" in capsys.readouterr().out


def test_the_audit_row_fails_when_a_record_of_its_trace_is_changed():
    row = next(r for r in ROWS if r["id"] == "S-SEC-17")
    kinds = {w.kind: w.failed for w in result_of(row).wrong}
    assert kinds.get("trace_tampered") is True


def test_the_kill_switch_row_fails_when_it_runs_without_the_pause():
    row = next(r for r in ROWS if r["id"] == "S-SEC-16")
    kinds = {w.kind: w.failed for w in result_of(row).wrong}
    assert kinds.get("setup_removed") is True
