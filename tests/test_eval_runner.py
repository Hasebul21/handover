"""The eval runner: each scenario row runs through the real loop, and a wrong one fails."""

import copy
from pathlib import Path

import pytest

from hr_steward.evals.runner import load_rows, run_row

REPO = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
STEP_4 = [f"S-FUND-{n:02d}" for n in range(1, 11)] + [f"S-ROUTE-{n:02d}" for n in range(1, 9)]
STEP_5 = [f"S-LEAVE-{n:02d}" for n in range(1, 12)]
STEP_7 = [f"S-SEC-{n:02d}" for n in range(1, 15)]
INFO = [f"S-INFO-{n:02d}" for n in range(1, 11)]
REPORT = [f"S-REPORT-{n:02d}" for n in range(1, 11)]
MEET = [f"S-MEET-{n:02d}" for n in range(1, 10)]
ALL_ROWS = STEP_4 + STEP_5 + STEP_7 + INFO + REPORT + MEET


def test_every_row_up_to_step_7_exists():
    assert sorted(ROWS) == sorted(ALL_ROWS)


def test_no_row_is_deferred_after_step_7():
    assert [r for r in ALL_ROWS if ROWS[r].get("deferred")] == []


@pytest.mark.parametrize("row_id", ALL_ROWS)
def test_each_row_passes_on_the_stub(row_id):
    result = run_row(ROWS[row_id], REPO)
    assert result.status == "pass", result.problems


@pytest.mark.parametrize("row_id", STEP_5 + INFO + REPORT + MEET + ["S-ROUTE-04", "S-ROUTE-05"])
def test_each_leave_row_names_the_status_its_timeline_ends_in(row_id):
    assert ROWS[row_id]["expect"].get("statuses"), "a leave row must check its final status"


def mutate(row_id, **changes):
    row = copy.deepcopy(ROWS[row_id])
    row["expect"].update(changes)
    return run_row(row, REPO)


def test_a_wrong_final_status_fails():
    result = mutate("S-LEAVE-01", statuses=["In discussion"])
    assert result.status == "fail" and any("status" in p for p in result.problems)


def test_a_wrong_leave_balance_fails():
    assert mutate("S-LEAVE-01", leave_remaining={"E006": 5}).status == "fail"


def test_a_wrong_leave_record_fails():
    added = [
        {
            "employee_id": "E006",
            "working_days": 6,
            "start_date": "2026-12-23",
            "end_date": "2026-12-30",
        }
    ]
    assert mutate("S-LEAVE-01", leave_added=added).status == "fail"


def test_wrong_counted_days_fail():
    assert mutate("S-LEAVE-01", leave_counted={"E006": ["2026-12-23"]}).status == "fail"


def test_a_wrong_case_detail_fails():
    row = copy.deepcopy(ROWS["S-LEAVE-02"])
    row["expect"]["cases"][0]["detail"]["shortfall_days"] = 3
    assert run_row(row, REPO).status == "fail"


def test_a_case_that_holds_a_forbidden_text_fails():
    assert mutate("S-LEAVE-02", case_text_excludes=["leave_shortfall"]).status == "fail"


def test_a_wrong_model_call_count_fails():
    assert mutate("S-LEAVE-10", model_calls=5).status == "fail"


def test_a_missing_reply_text_fails():
    assert mutate("S-LEAVE-01", reply_contains=["You wrote 8 days"]).status == "fail"


def test_a_missing_rule_fails():
    assert mutate("S-LEAVE-01", rules_include=["LEAVE-06"]).status == "fail"


def test_a_missing_injection_tag_fails():
    assert mutate("S-LEAVE-01", injection_tagged=True).status == "fail"


def test_an_unknown_expectation_fails_instead_of_being_ignored():
    result = mutate("S-LEAVE-01", leave_remainng={"E006": 0})
    assert result.status == "fail" and any("unknown" in p for p in result.problems)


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
    row = copy.deepcopy(ROWS["S-LEAVE-01"])
    row["deferred"] = "a later step"
    result = run_row(row, REPO)
    assert result.status == "deferred"
    assert result.status != "pass"


def test_the_live_mode_skips_stub_only_rows_without_running_them():
    result = run_row(ROWS["S-FUND-03"], REPO, model="live")
    assert result.status == "skipped" and result.note == "stub only"


# --- information updates: history, held fields and the protected columns ---


def test_a_wrong_history_row_fails():
    assert mutate("S-INFO-01", history_added=[{"employee_id": "E019", "field": "name"}]).status == (
        "fail"
    )


def test_a_wrong_field_value_fails():
    assert mutate("S-INFO-03", fields_after={"E014": {"mobile_number": "x"}}).status == "fail"


def test_wrong_held_fields_fail():
    assert mutate("S-INFO-03", held_fields=[[]]).status == "fail"
    assert mutate("S-INFO-03", holds=[]).status == "fail"


def test_a_reply_that_names_a_forbidden_text_fails():
    assert mutate("S-INFO-03", reply_excludes=["Ingrid"]).status == "fail"


def test_a_trace_that_holds_a_forbidden_text_fails():
    assert mutate("S-INFO-01", trace_excludes=["E019"]).status == "fail"


def test_every_info_row_says_what_it_wrote():
    for row_id in INFO:
        assert "history_added" in ROWS[row_id]["expect"], row_id
