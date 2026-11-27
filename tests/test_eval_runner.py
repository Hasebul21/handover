"""The eval runner: each scenario row runs through the real loop, and a wrong one fails."""

import copy
from pathlib import Path

import pytest

from hr_steward.evals.runner import load_rows, run_row

REPO = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
STEP_4 = [f"S-FUND-{n:02d}" for n in range(1, 11)] + [f"S-ROUTE-{n:02d}" for n in range(1, 9)]


def test_every_step_4_row_exists():
    assert sorted(ROWS) == sorted(STEP_4)


@pytest.mark.parametrize("row_id", STEP_4)
def test_each_row_passes_on_the_stub_or_is_deferred_with_a_reason(row_id):
    result = run_row(ROWS[row_id], REPO)
    if ROWS[row_id].get("deferred"):
        assert result.status == "deferred" and result.note
    else:
        assert result.status == "pass", result.problems


def test_a_row_with_a_wrong_expected_outcome_fails():
    row = copy.deepcopy(ROWS["S-FUND-03"])
    row["expect"]["requests"] = [{"outcome": "completed", "rule_id": "FUND-06"}]
    result = run_row(row, REPO)
    assert result.status == "fail"
    assert any("requests" in p for p in result.problems)


def test_a_row_with_a_wrong_state_change_fails():
    row = copy.deepcopy(ROWS["S-FUND-01"])
    row["expect"]["remaining_cents"] = {"E011": 10000}
    assert run_row(row, REPO).status == "fail"


def test_a_row_with_a_wrong_reply_fails():
    row = copy.deepcopy(ROWS["S-FUND-09"])
    row["expect"]["replies"] = row["expect"]["replies"][:1]  # leave out the TPL-13 notice
    assert run_row(row, REPO).status == "fail"


def test_a_deferred_row_never_counts_as_passed():
    result = run_row(ROWS["S-ROUTE-05"], REPO)
    assert result.status == "deferred"
    assert result.status != "pass"


def test_the_live_mode_skips_stub_only_rows_without_running_them():
    result = run_row(ROWS["S-FUND-03"], REPO, model="live")
    assert result.status == "skipped" and result.note == "stub only"
