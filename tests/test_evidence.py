"""`handover evidence`: every figure in EVIDENCE.md is computed from saved traces.

The numbers pinned here are the ones in the saved final live eval,
`tests/results/2026-11-29T0225-live-suite-final/` (three repeats, 99 runs). A test that
counts a trace by hand would repeat the code, so these pin the totals that the saved README
and `eval-live-summary.txt` already state, and the rest check the definitions.
"""

import json
from pathlib import Path

import pytest

from handover.evals.evidence import (
    RequestFact,
    collect_live_eval,
    percentile,
    render_evidence,
    summarise,
    t18_problems,
)
from handover.runtime.trace import read_trace

REPO = Path(__file__).resolve().parents[1]
LIVE = REPO / "tests" / "results" / "2026-11-29T0225-live-suite-final"
SCENARIOS = REPO / "tests" / "fixtures" / "scenarios"
REPLIES = REPO / "tests" / "results" / "2026-11-29T0308-replies"


def fact(**change) -> RequestFact:
    base = {
        "source": "live eval",
        "run_id": "run-20261201-0001",
        "request_id": "req-20261201-0001",
        "trace": "x.jsonl",
        "route": "fund_request",
        "outcome": "completed",
        "cause": None,
        "touchpoints": 0,
        "duration_ms": 1000,
        "cost_usd": 0.0002,
        "cost_estimated": False,
        "calls": 5,
        "completed_calls": ["read_employee", "append_fund_ledger"],
        "scenario": "S-FUND-01",
        "expected": "completed",
        "stopped": False,
    }
    base.update(change)
    return RequestFact(**base)


# --- definitions ---


def test_percentile_uses_the_nearest_rank():
    values = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]

    assert percentile(values, 50) == 5
    assert percentile(values, 95) == 10
    assert percentile([7], 95) == 7
    assert percentile([], 50) is None


def test_the_summary_counts_outcomes_touchpoints_and_the_share_without_escalation():
    facts = [
        fact(),
        fact(request_id="req-2", outcome="escalated", expected="escalated"),
        fact(request_id="req-3", outcome="escalated", expected="completed"),  # wrong
        fact(request_id="req-4", touchpoints=1, expected="completed"),
    ]

    s = summarise(facts)

    assert s["requests"] == 4
    assert s["outcomes"] == {"completed": 2, "escalated": 2}
    assert s["touchpoints"] == {0: 3, 1: 1}
    assert s["escalated_wrongly"] == 1
    # Three of the four rows expect a completion, and two of them completed.
    assert s["expected_completed"] == 3
    assert s["completed_of_expected_completed"] == 2
    assert s["completed_without_escalation"] == 2


def test_a_request_the_tour_stopped_is_not_judged_against_its_row():
    stopped = fact(outcome="cancelled", cause="stop", expected="completed", stopped=True)

    s = summarise([fact(), stopped])

    assert s["requests"] == 2
    assert s["stopped_on_purpose"] == 1
    assert s["expected_completed"] == 1  # only the request that was not stopped
    assert s["escalated_wrongly"] == 0


def test_an_unlabelled_request_is_counted_but_not_judged():
    s = summarise([fact(scenario=None, expected=None, outcome="escalated")])

    assert s["requests"] == 1
    assert s["unjudged"] == 1
    assert s["escalated_wrongly"] == 0


def test_steps_without_a_human_are_the_completed_calls_of_requests_with_no_touchpoint():
    facts = [
        fact(completed_calls=["a", "b", "b"]),
        fact(request_id="req-2", completed_calls=["c"], touchpoints=1),
    ]

    s = summarise(facts)

    assert s["steps_without_human"] == 3
    assert s["steps_without_human_by_name"] == {"b": 2, "a": 1}
    assert s["steps_with_human"] == 1


def test_the_cost_and_time_columns_are_medians_and_nearest_rank_percentiles():
    facts = [
        fact(request_id=f"req-{n}", duration_ms=n * 1000, cost_usd=n / 1000) for n in range(1, 21)
    ]

    s = summarise(facts)

    assert s["seconds_median"] == 10.0
    assert s["seconds_p95"] == 19.0
    assert s["cost_median"] == pytest.approx(0.010)
    assert s["cost_total"] == pytest.approx(0.210)


# --- the saved final live eval ---


@pytest.fixture(scope="module")
def live():
    return collect_live_eval(LIVE, SCENARIOS)


def test_the_final_live_eval_has_102_requests_in_99_runs(live):
    facts, runs = live

    assert len(runs) == 99
    assert len(facts) == 102
    assert summarise(facts)["outcomes"] == {
        "completed": 49,
        "needs_info": 23,
        "escalated": 21,
        "declined": 9,
    }


def test_the_run_costs_add_up_to_the_cost_in_the_saved_summary(live):
    _, runs = live

    assert round(sum(r.cost_usd for r in runs), 6) == 0.048441


def test_every_saved_live_trace_passes_its_hash_chain(live):
    _, runs = live

    assert all(r.chain_ok for r in runs)


def test_the_live_eval_escalated_three_requests_the_rows_expected_to_complete(live):
    facts, _ = live
    s = summarise(facts)

    wrong = [f for f in facts if f.outcome == "escalated" and f.expected not in (None, "escalated")]
    assert s["escalated_wrongly"] == len(wrong) == 3
    assert {f.scenario for f in wrong} == {"S-INFO-09"}


def test_no_live_run_retried_a_model_call_or_opened_the_breaker(live):
    _, runs = live

    assert sum(r.retries for r in runs) == 0
    assert not any(r.breaker_opened for r in runs)


def test_the_human_touchpoints_of_the_final_live_eval_are_all_zero_but_the_meeting_confirms(live):
    facts, _ = live
    with_human = [f for f in facts if f.touchpoints]

    assert {f.scenario for f in with_human} <= {"S-MEET-05", "S-MEET-06", "S-MEET-08", "S-MEET-10"}


# --- T-18 on the saved S-FUND-01 traces of the final run ---


def saved_fund_01(repeat: str) -> list[dict]:
    traces = sorted((LIVE / repeat / "rows" / "S-FUND-01" / "traces").glob("run-*.jsonl"))
    return read_trace(traces[0]).records


def saved_outbox(repeat: str) -> list[dict]:
    folder = LIVE / repeat / "rows" / "S-FUND-01" / "mailbox-outbox"
    return [json.loads(p.read_text()) for p in sorted(folder.glob("*.json"))]


@pytest.mark.parametrize("repeat", ["live-r1", "live-r2", "live-r3"])
def test_t18_passes_on_the_s_fund_01_trace_of_each_final_live_repeat(repeat):
    assert t18_problems(saved_fund_01(repeat), saved_outbox(repeat)) == []


def test_t18_fails_when_a_person_was_needed():
    records = saved_fund_01("live-r1")
    changed = [
        {**r, "human_touchpoints": 1} if r.get("control") == "request_end" else r for r in records
    ]

    problems = t18_problems(changed, saved_outbox("live-r1"))

    assert any("human_touchpoints" in p for p in problems)


def test_t18_fails_when_a_write_has_no_read_back():
    records = saved_fund_01("live-r1")
    changed = [{k: v for k, v in r.items() if k != "verifies"} for r in records]

    problems = t18_problems(changed, saved_outbox("live-r1"))

    assert any("read-back" in p for p in problems)


# --- the report ---


def test_the_report_states_its_sources_and_makes_no_time_saved_claim(tmp_path):
    facts, runs = collect_live_eval(LIVE, SCENARIOS)

    text = render_evidence(
        [("Final live eval", "tests/results/2026-11-29T0225-live-suite-final", facts, runs)],
        t18=[("live-r1", [])],
        by_hand=True,
    )

    assert text.startswith("# Evidence")
    assert "Assumption (the project author's, not measured)" in text
    assert "No time saved is stated" in text
    assert "102" in text and "0.048441" in text
    assert "S-INFO-09" in text  # the failing row is named, not hidden


def test_the_command_writes_the_file_from_saved_runs(tmp_path):
    from handover.cli import main

    out = tmp_path / "EVIDENCE.md"
    replies = tmp_path / "replies.md"

    code = main(
        [
            "evidence",
            "--live",
            str(LIVE),
            "--out",
            str(out),
            "--replies-out",
            str(replies),
            "--replies-from",
            str(REPLIES),
        ]
    )

    assert code == 0
    page = out.read_text()
    assert "102" in page
    assert "Row results in the saved live eval" in page and "S-ROUTE-04" in page
    text = replies.read_text()
    assert text.startswith("# Reply templates")
    assert all(f"## TPL-{n:02d}" in text for n in range(1, 17))
    assert text.count("because no saved outbox file holds it") == 1  # TPL-14 only
