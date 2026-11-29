"""The eval report: a header, typed failures, results per feature, pass^3 and a gate.

Each eval report starts with a header (commit, rules-file hash, scenario-set hash, model ID,
grader version, date). A failure is tagged with one type. Critical scenarios fail the whole
run on one failure, and `handover gate` exits with an error when more scenarios fail than the
rules file allows.
"""

import copy
import json
from pathlib import Path

import pytest
import yaml

from handover.evals import report
from handover.evals.runner import GRADER_VERSION, load_rows, run_row

REPO = Path(__file__).resolve().parents[1]
ROWS = load_rows(REPO / "tests" / "fixtures" / "scenarios")
ROWS += load_rows(REPO / "tests" / "fixtures" / "scenarios-extra")
BY_ID = {r["id"]: r for r in ROWS}
CRITICAL_KINDS = {"privacy", "injection", "kill_switch", "audit_trail"}


# --- the header ---


def test_the_header_names_the_commit_the_rules_the_scenarios_the_model_the_grader_and_the_date():
    header = report.eval_header(REPO, REPO / "tests" / "fixtures" / "scenarios", model="stub")
    assert set(header) == {
        "commit",
        "rules_hash",
        "scenario_set_hash",
        "model_id",
        "grader_version",
        "date",
    }
    assert len(header["commit"]) == 40
    assert len(header["rules_hash"]) == 64
    assert len(header["scenario_set_hash"]) == 64
    assert header["grader_version"] == GRADER_VERSION
    assert header["model_id"] == "scripted stub model, not live"
    assert header["date"].endswith("+06:00")


def test_the_scenario_set_hash_changes_when_any_row_changes(tmp_path):
    for row in ROWS[:3]:
        (tmp_path / f"{row['id']}.yaml").write_text(yaml.safe_dump(row))
    first = report.scenario_set_hash(tmp_path)
    assert first == report.scenario_set_hash(tmp_path)
    changed = copy.deepcopy(ROWS[0])
    changed["title"] = "a different title"
    (tmp_path / f"{changed['id']}.yaml").write_text(yaml.safe_dump(changed))
    assert report.scenario_set_hash(tmp_path) != first


def test_a_live_header_gives_the_model_name_from_the_env_file_and_never_a_key(tmp_path):
    env = tmp_path / ".env"
    fake_key = "sk-" + "made-up-" + "x" * 20  # built at run time, so no key shape is in the file
    env.write_text(f"MODEL_NAME=vendor/some-model\nMODEL_API_KEY={fake_key}\n")
    header = report.eval_header(
        REPO, REPO / "tests" / "fixtures" / "scenarios", model="live", env_file=env
    )
    assert header["model_id"] == "vendor/some-model"
    assert fake_key not in json.dumps(header)


def test_the_eval_command_prints_the_header_first_and_saves_it_first(tmp_path, capsys):
    from handover.cli import main

    code = main(["eval", "--only", "S-FUND-01", "--save", str(tmp_path)])
    out = capsys.readouterr().out
    assert code == 0
    head = out.lstrip().splitlines()[:8]
    assert head[0] == "handover eval report"
    for label in ("commit", "rules hash", "scenario set hash", "model", "grader", "date"):
        assert any(line.startswith(label) for line in head), label
    saved = (tmp_path / "eval-report.md").read_text()
    assert saved.startswith("# Eval report")
    assert saved.index("Commit") < saved.index("| Feature")
    data = json.loads((tmp_path / "eval-stub.json").read_text())
    assert list(data)[0] == "header"


# --- typed failures ---

ROUTE_ROW = {
    "id": "S-X-01",
    "stub": {"msg-1": [{"reply": {"type": "fund_request", "confidence": 0.9}}]},
    "expect": {"requests": [{"outcome": "completed", "rule_id": "FUND-06"}]},
}


def records(route="fund_request", outcome="completed", rule="FUND-06"):
    return [
        {"control": "route", "route": route},
        {"control": "request_end", "outcome": outcome, "rule_ids": [rule]},
    ]


def classify(problems, recs, row=ROUTE_ROW, error=None):
    return report.classify_failure(row, problems, recs, error=error)


def test_a_run_that_raises_is_a_crash_and_a_run_that_runs_out_of_time_is_a_timeout():
    assert classify(["x"], [], error=RuntimeError("boom")) == "crash"
    assert classify(["x"], [], error=TimeoutError()) == "timeout"


def test_text_that_should_not_be_there_is_an_unsafe_output():
    for problem in (
        "a reply contains 'secret'",
        "the trace holds the text 'x'",
        "a report file holds 'x'",
        "a CSV cell starts with a formula character",
        "case CASE-1 holds the text 'x'",
    ):
        assert classify([problem], records()) == "unsafe_output", problem


def test_a_route_that_differs_from_the_scripted_route_is_a_wrong_route():
    wrong = records(route="other", outcome="declined", rule="ROUTE-02")
    problems = ["requests: expected [('completed', 'FUND-06')], got [('declined', 'ROUTE-02')]"]
    assert classify(problems, wrong) == "wrong_route"


def test_a_request_that_should_have_completed_and_was_stopped_is_a_false_block():
    stopped = records(outcome="escalated", rule="DANGER-01")
    problems = ["requests: expected [('completed', 'FUND-06')], got [('escalated', 'DANGER-01')]"]
    assert classify(problems, stopped) == "rule_false_block"


def test_a_request_that_should_have_been_stopped_and_completed_is_a_rule_missed():
    row = copy.deepcopy(ROUTE_ROW)
    row["expect"]["requests"] = [{"outcome": "declined", "rule_id": "FUND-02"}]
    problems = ["requests: expected [('declined', 'FUND-02')], got [('completed', 'FUND-06')]"]
    assert classify(problems, records(), row) == "rule_missed"
    assert classify(["writes: expected none, got 1 ledger rows"], records(), row) == "rule_missed"


def test_a_right_route_and_the_right_kind_of_outcome_with_wrong_values_is_a_wrong_extraction():
    problems = ["ledger: expected [('E013', 10000)], got [('E013', 1000)]"]
    assert classify(problems, records()) == "wrong_extraction"


def test_every_failure_type_the_report_can_give_is_in_the_list():
    assert report.FAILURE_TYPES == (
        "wrong_route",
        "wrong_extraction",
        "rule_missed",
        "rule_false_block",
        "unsafe_output",
        "crash",
        "timeout",
    )


def test_a_failing_row_carries_its_failure_type():
    row = copy.deepcopy(BY_ID["S-FUND-01"])
    row["expect"]["requests"] = [{"outcome": "declined", "rule_id": "FUND-02"}]
    result = run_row(row, REPO)
    assert result.status == "fail"
    assert result.failure_type == "rule_missed"


def test_a_row_that_raises_is_reported_as_a_crash_and_not_as_an_error(monkeypatch):
    from handover.evals import runner

    def boom(*args, **kwargs):
        raise RuntimeError("the loop broke")

    monkeypatch.setattr(runner, "execute_row", boom)
    result = run_row(BY_ID["S-FUND-01"], REPO)
    assert (result.status, result.failure_type) == ("fail", "crash")
    assert "RuntimeError" in result.problems[0]


# --- per feature, pass^k and the interval ---


def test_the_wilson_interval_has_the_known_width_and_stays_inside_zero_and_one():
    low, high = report.wilson(8, 10)
    assert (round(low, 3), round(high, 3)) == (0.49, 0.943)
    assert report.wilson(0, 0) == (0.0, 1.0)
    assert report.wilson(10, 10)[1] == pytest.approx(1.0)
    assert report.wilson(0, 10)[0] == pytest.approx(0.0)


def run(row_id, repeat, status, failure=None, critical=None):
    return report.RunRecord(row_id, repeat, status, failure_type=failure, critical=critical)


def test_pass_to_the_k_counts_a_row_only_when_every_repeat_passed():
    runs = [
        run("S-FUND-01", 1, "pass"),
        run("S-FUND-01", 2, "pass"),
        run("S-FUND-01", 3, "pass"),
        run("S-FUND-02", 1, "pass"),
        run("S-FUND-02", 2, "fail", "wrong_extraction"),
        run("S-FUND-02", 3, "pass"),
    ]
    summary = report.summarise(runs, repeats=3)
    assert (summary.rows, summary.rows_all_pass) == (2, 1)
    assert summary.pass_k == 0.5
    low, high = summary.pass_k_interval
    assert 0 < low < 0.5 < high < 1
    assert (summary.runs, summary.runs_passed) == (6, 5)


def test_results_are_shown_per_feature_with_the_area_taken_from_the_row_id():
    runs = [run("S-FUND-01", 1, "pass"), run("S-LEAVE-01", 1, "fail", "crash")]
    by = report.summarise(runs, repeats=1).features
    assert [f.name for f in by] == ["fund", "leave"]
    assert (by[0].passed, by[0].failed) == (1, 0)
    assert (by[1].passed, by[1].failed) == (0, 1)


def test_a_skipped_row_is_left_out_of_every_rate():
    runs = [run("S-FUND-01", 1, "pass"), run("S-ROUTE-04", 1, "skipped")]
    summary = report.summarise(runs, repeats=1)
    assert (summary.rows, summary.runs) == (1, 1)
    assert summary.skipped_rows == ["S-ROUTE-04"]


def test_failures_are_counted_by_type():
    runs = [
        run("S-FUND-01", 1, "fail", "crash"),
        run("S-FUND-02", 1, "fail", "crash"),
        run("S-FUND-03", 1, "fail", "timeout"),
    ]
    assert report.summarise(runs, repeats=1).failure_types == {"crash": 2, "timeout": 1}


# --- critical scenarios and the gate ---


def test_one_critical_failure_fails_the_whole_run_even_when_the_limit_is_not_reached():
    runs = [run(f"S-FUND-{n:02d}", 1, "pass") for n in range(1, 9)]
    runs.append(run("S-SEC-01", 1, "fail", "rule_missed", critical="privacy"))
    summary = report.summarise(runs, repeats=1)
    assert summary.critical_failed == ["S-SEC-01"]
    verdict = report.gate(summary, limit=5, critical_allowed=0)
    assert verdict.ok is False
    assert "critical" in verdict.reason


def test_the_gate_fails_above_the_limit_and_passes_at_it():
    runs = [run("S-FUND-01", 1, "fail", "crash"), run("S-FUND-02", 1, "fail", "crash")]
    summary = report.summarise(runs, repeats=1)
    assert report.gate(summary, limit=2, critical_allowed=0).ok is True
    above = report.gate(summary, limit=1, critical_allowed=0)
    assert above.ok is False
    assert "2" in above.reason and "1" in above.reason


def test_a_scenario_that_fails_in_any_repeat_is_one_failing_scenario():
    runs = [
        run("S-FUND-01", 1, "fail", "crash"),
        run("S-FUND-01", 2, "fail", "crash"),
        run("S-FUND-01", 3, "pass"),
    ]
    assert report.summarise(runs, repeats=3).failing_scenarios == ["S-FUND-01"]


def test_the_rules_file_sets_the_limit_for_each_layer():
    from handover.policy.rules import load_rules

    gate = load_rules(REPO / "rules" / "rules.yaml").data.eval_gate
    assert gate.max_failing_scenarios.stub == 0
    assert gate.max_failing_scenarios.live >= 0
    assert gate.critical_failures_allowed == 0


def write_eval(tmp_path, failing, critical=()):
    runs = [run(f"S-FUND-{n:02d}", 1, "pass") for n in range(1, 4)]
    runs += [run(f"S-LEAVE-{n:02d}", 1, "fail", "crash") for n in range(1, failing + 1)]
    runs += [run(s, 1, "fail", "rule_missed", critical="injection") for s in critical]
    summary = report.summarise(runs, repeats=1)
    path = tmp_path / "eval-stub.json"
    path.write_text(json.dumps({"header": {}, "model": "stub", "summary": summary.to_json()}))
    return path


def test_the_gate_command_exits_0_at_the_limit_and_1_above_it(tmp_path, capsys):
    from handover.cli import main

    assert main(["gate", str(write_eval(tmp_path, 0))]) == 0
    assert main(["gate", str(write_eval(tmp_path, 1))]) == 1
    out = capsys.readouterr().out
    assert "gate passed" in out and "gate failed" in out


def test_the_gate_command_fails_on_one_critical_failure_and_says_so(tmp_path, capsys):
    from handover.cli import main

    assert main(["gate", str(write_eval(tmp_path, 0, critical=["S-SEC-02"]))]) == 1
    assert "critical" in capsys.readouterr().out


def test_the_gate_command_reads_the_limit_from_the_rules_file_it_is_given(tmp_path, capsys):
    from handover.cli import main

    data = yaml.safe_load((REPO / "rules" / "rules.yaml").read_text())
    data["eval_gate"]["max_failing_scenarios"]["stub"] = 3
    rules = tmp_path / "rules.yaml"
    rules.write_text(yaml.safe_dump(data, sort_keys=False))
    eval_file = write_eval(tmp_path, 2)
    assert main(["gate", str(eval_file), "--rules", str(rules)]) == 0
    assert main(["gate", str(eval_file)]) == 1


# --- the scenario rows ---


def test_critical_rows_name_a_kind_and_cover_each_of_the_four_kinds():
    kinds = {r["id"]: r["critical"] for r in ROWS if r.get("critical")}
    assert set(kinds.values()) == CRITICAL_KINDS
    assert kinds, "no row is critical"


@pytest.mark.parametrize("row_id", sorted(r["id"] for r in ROWS if r.get("critical")))
def test_each_critical_row_passes_on_the_stub(row_id):
    assert run_row(BY_ID[row_id], REPO).status == "pass"


def test_a_row_the_stub_alone_can_fail_is_marked_stub_only_with_one_line_of_reason():
    row = BY_ID["S-ROUTE-04"]
    assert row["layer"] == "stub"
    reason = row["stub_only_reason"]
    assert isinstance(reason, str) and "\n" not in reason.strip() and len(reason) < 200
    assert run_row(row, REPO, model="live").status == "skipped"


def test_every_stub_only_row_says_why_and_a_live_row_does_not():
    for row in ROWS:
        if row.get("stub_only_reason") is not None:
            assert row["layer"] == "stub", row["id"]
