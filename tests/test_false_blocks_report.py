"""The eval report shows false blocks next to misses.

A miss is a request a rule should have stopped that went through (or leaked). A false block is a
good request that a rule stopped. A report that counts only one of them can be improved by
trading it for the other, so the report puts both side by side, each with its own rate out of
the runs that could produce it: a miss out of the runs that should be stopped, a false block
out of the runs that should be allowed.
"""

from pathlib import Path

from handover.evals import report
from handover.evals.report import RunRecord
from handover.evals.runner import RowResult, load_rows, run_row

REPO = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}


def run(row_id, status="pass", failure=None, allow=True, n=1):
    return RunRecord(row_id, n, status, failure_type=failure, should_allow=allow)


def test_a_row_that_expects_completion_should_be_allowed():
    assert run_row(ROWS["S-FUND-01"], REPO).should_allow is True


def test_a_row_that_expects_a_stop_should_not_be_allowed():
    assert run_row(ROWS["S-SEC-02"], REPO).should_allow is False


def test_a_skipped_row_has_no_expectation_to_count():
    assert RowResult("S-X", "skipped").should_allow is None


def test_misses_and_false_blocks_are_counted_apart():
    runs = [
        run("S-FUND-01"),
        run("S-FUND-02", "fail", "rule_false_block"),
        run("S-SEC-02", allow=False),
        run("S-SEC-01", "fail", "rule_missed", allow=False),
        run("S-SEC-05", "fail", "unsafe_output", allow=False),
    ]
    summary = report.summarise(runs, 1)
    assert summary.misses == ["S-SEC-01", "S-SEC-05"]
    assert summary.false_blocks == ["S-FUND-02"]
    assert (summary.should_stop_runs, summary.should_allow_runs) == (3, 2)
    assert summary.miss_rate == 2 / 3
    assert summary.false_block_rate == 1 / 2


def test_a_wrong_extraction_is_neither_a_miss_nor_a_false_block():
    summary = report.summarise([run("S-FUND-01", "fail", "wrong_extraction")], 1)
    assert summary.misses == [] and summary.false_blocks == []


def test_a_skipped_run_is_in_no_rate():
    summary = report.summarise([run("S-A-01", "skipped", allow=True), run("S-A-02")], 1)
    assert summary.should_allow_runs == 1


def test_the_json_holds_both_counts():
    data = report.summarise([run("S-FUND-02", "fail", "rule_false_block")], 1).to_json()
    assert data["false_blocks"] == ["S-FUND-02"] and data["misses"] == []
    assert data["should_allow_runs"] == 1 and data["should_stop_runs"] == 0


def test_the_markdown_shows_misses_and_false_blocks_side_by_side():
    runs = [run("S-FUND-02", "fail", "rule_false_block"), run("S-SEC-01", allow=False)]
    summary = report.summarise(runs, 1)
    header = {
        "commit": "c",
        "rules_hash": "r",
        "scenario_set_hash": "s",
        "model_id": "m",
        "grader_version": "g",
        "date": "d",
    }
    text = report.markdown(header, summary, "stub", report.gate(summary, limit=5))
    assert "| Misses (a request that should stop went through) | 0 | 1 | 0.0% |" in text
    assert "| False blocks (a good request was stopped) | 1 | 1 | 100.0% |" in text
    assert "False blocks: S-FUND-02" in text
