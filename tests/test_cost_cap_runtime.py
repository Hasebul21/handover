"""The effective cap reaches the run: the arming record names it and the hook enforces it."""

import asyncio
from pathlib import Path

import pytest

from hr_steward.runtime.stub_model import Reply

from support.builders import make_run, model_call
from support.rules import WITHOUT_REQUEST_FUSES, shipped_rules
from support.traces import record_in_state, records, states

SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"


def arming_of(path) -> dict:
    return next(r for r in records(path) if r.get("control") == "arming")


def dispatch_one(run, call):
    result = asyncio.run(run.dispatch(call))
    run.close()
    return result, records(run.trace_path)


def test_without_an_env_limit_the_run_uses_the_rules_cap(runtime):
    run = make_run(runtime, rules=shipped_rules(**WITHOUT_REQUEST_FUSES))
    run.close()

    assert arming_of(run.trace_path)["budgets"]["cost_cap_usd"] == 2.0


def test_a_lower_env_limit_is_the_cap_the_run_is_armed_with(runtime):
    run = make_run(runtime, rules=shipped_rules(**WITHOUT_REQUEST_FUSES), cost_cap_usd=0.75)
    run.close()

    assert arming_of(run.trace_path)["budgets"]["cost_cap_usd"] == 0.75


def test_a_lower_env_limit_stops_a_call_the_rules_cap_would_allow(runtime):
    run = make_run(
        runtime,
        script=[Reply({}, cost_usd=1.5)],
        rules=shipped_rules(**WITHOUT_REQUEST_FUSES),
        cost_cap_usd=1.0,
    )

    result, recs = dispatch_one(run, model_call())

    assert states(recs, result.call_id) == ["proposed", "denied"]
    assert record_in_state(recs, result.call_id, "denied")["policy_rule"] == "BUDGET-01"


def test_the_same_call_is_allowed_under_the_rules_cap_alone(runtime):
    run = make_run(
        runtime, script=[Reply({}, cost_usd=1.5)], rules=shipped_rules(**WITHOUT_REQUEST_FUSES)
    )

    result, _ = dispatch_one(run, model_call())

    assert result.ok


def test_a_higher_value_can_never_raise_the_cap_above_the_rules_file(runtime):
    run = make_run(
        runtime,
        script=[Reply({}, cost_usd=2.5)],
        rules=shipped_rules(**WITHOUT_REQUEST_FUSES),
        cost_cap_usd=50.0,
    )

    result, recs = dispatch_one(run, model_call())

    assert arming_of(run.trace_path)["budgets"]["cost_cap_usd"] == 2.0
    assert record_in_state(recs, result.call_id, "denied")["policy_rule"] == "BUDGET-01"


def test_a_call_that_lands_exactly_on_the_lower_cap_is_allowed(runtime):
    run = make_run(
        runtime,
        script=[Reply({}, cost_usd=0.75)],
        rules=shipped_rules(**WITHOUT_REQUEST_FUSES),
        cost_cap_usd=0.75,
    )

    result, _ = dispatch_one(run, model_call())

    assert result.ok


@pytest.mark.parametrize("bad", [0, -1.0, float("nan"), float("inf")])
def test_a_cap_that_is_not_a_positive_number_is_refused_before_any_run_starts(runtime, bad):
    with pytest.raises(ValueError, match="positive"):
        make_run(runtime, rules=shipped_rules(**WITHOUT_REQUEST_FUSES), cost_cap_usd=bad)

    assert list(runtime.traces_dir.glob("run-*.jsonl")) == []


def test_a_cap_without_the_rules_file_is_a_mistake_and_is_refused(runtime):
    with pytest.raises(ValueError, match="rules"):
        make_run(runtime, cost_cap_usd=1.0)
