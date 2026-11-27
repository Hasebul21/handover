"""The model failure table, with the scripted stub model.

Each test plays one failure and checks four things: how many attempts were made, the
request outcome, that no state changed (the write tool never ran), and the trace records.
The waits are recorded, never slept: `sleep` is a recorder.
"""

import asyncio
from pathlib import Path

import pytest

from hr_steward.policy.rules import load_rules
from hr_steward.runtime.model import ModelRequest
from hr_steward.runtime.model_call import RetryPolicy, call_model
from hr_steward.runtime.stub_model import Fail, Reply
from hr_steward.runtime.tools import Effect

from support.builders import make_run
from support.fakes import FakeTool
from support.traces import call_records, controls, records

CONTROL_TEST = "model-failure-table"
SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["type", "confidence"],
    "properties": {
        "type": {"type": "string", "enum": ["fund_request", "other"]},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
}
GOOD = {"type": "fund_request", "confidence": 0.9}


class Sleeps:
    def __init__(self):
        self.waits: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


def route_request(max_tokens=200):
    return ModelRequest(
        messages=[{"role": "user", "content": "Classify."}],
        schema=SCHEMA,
        schema_name="route",
        max_tokens=max_tokens,
        prompt_id="P-ROUTE",
    )


def start(runtime, script, **extra):
    ledger = FakeTool("ledger entry written")
    run = make_run(
        runtime,
        {"append_fund_ledger": (Effect.REVERSIBLE_WRITE, ledger)},
        script,
        rules=load_rules(SHIPPED),
        **extra,
    )
    return run, ledger


def repair_builder(seen):
    def repair(original, errors, invalid_text, number):
        seen.append((list(errors), invalid_text, number))
        return ModelRequest(
            messages=[{"role": "user", "content": f"Repair {number}"}],
            schema=original.schema,
            schema_name=original.schema_name,
            max_tokens=original.max_tokens,
            prompt_id="P-REPAIR",
        )

    return repair


async def handle(run, ledger_tool, request_id, sleep, repair=None):
    """A minimal handler: classify, then write only if the model call succeeded."""
    if not run.start_request(request_id, channel="chat:hr"):
        return None
    outcome = await call_model(
        run.dispatcher,
        route_request(),
        request_id=request_id,
        feature="route",
        reason="Classify the request.",
        step=1,
        policy=RetryPolicy.from_rules(load_rules(SHIPPED)),
        repair=repair,
        sleep=sleep,
        jitter=lambda: 0.0,
    )
    if not outcome.ok:
        run.end_request(
            request_id,
            outcome.outcome,
            cause=outcome.cause,
            rule_ids=list(outcome.rule_ids),
            fatal=outcome.fatal,
        )
        return outcome
    await ledger_tool({"request_id": request_id})  # stands in for the dispatched write
    run.end_request(request_id, "completed")
    return outcome


def model_calls(recs):
    ids = [r["call_id"] for r in recs if r["type"] == "call" and r["state"] == "proposed"]
    return [i for i in ids if call_records(recs, i)[0]["kind"] == "model"]


def final(recs, call_id):
    return call_records(recs, call_id)[-1]


def request_end(recs, request_id):
    found = [r for r in controls(recs, "request_end") if r["request_id"] == request_id]
    assert len(found) == 1
    return found[0]


def assert_no_state_change(recs, ledger):
    assert ledger.calls == []
    assert not [r for r in recs if r["type"] == "call" and r.get("kind") == "tool"]


def play(runtime, script, request_ids=("req-20261201-0001",), repair=None):
    run, ledger = start(runtime, script)
    sleeps = Sleeps()

    async def go():
        return [await handle(run, ledger, rid, sleeps, repair) for rid in request_ids]

    outcomes = asyncio.run(go())
    run.finish("failed" if any(o is None or not o.ok for o in outcomes) else "completed")
    return run, ledger, sleeps, outcomes, records(run.trace_path)


# --- a timeout --------------------------------------------------------------------------


def test_a_timeout_is_retried_with_backoff_and_then_succeeds(runtime):
    run, ledger, sleeps, [outcome], recs = play(runtime, [Fail("timeout"), Reply(GOOD)])
    assert outcome.ok and outcome.attempts == 2
    first, second = model_calls(recs)
    assert final(recs, first)["state"] == "failed"
    assert final(recs, first)["error_class"] == "timeout"
    retry = call_records(recs, second)[0]
    assert (retry["attempt"], retry["retry_of"], retry["max_attempts"]) == (2, first, 3)
    assert retry["backoff_ms"] == 500
    assert sleeps.waits == [0.5]
    assert request_end(recs, "req-20261201-0001")["outcome"] == "completed"
    assert ledger.calls == [{"request_id": "req-20261201-0001"}]


def test_three_timeouts_fail_the_request_with_no_state_change(runtime):
    run, ledger, sleeps, [outcome], recs = play(runtime, [Fail("timeout")] * 3)
    assert (outcome.outcome, outcome.cause, outcome.attempts) == ("failed", "model_unavailable", 3)
    calls = model_calls(recs)
    assert len(calls) == 3
    assert [call_records(recs, c)[0]["attempt"] for c in calls] == [1, 2, 3]
    assert [final(recs, c)["state"] for c in calls] == ["failed"] * 3
    assert sleeps.waits == [0.5, 1.0]  # no wait after the last attempt
    end = request_end(recs, "req-20261201-0001")
    assert (end["outcome"], end["cause"], end["calls"]) == ("failed", "model_unavailable", 3)
    assert_no_state_change(recs, ledger)


@pytest.mark.parametrize("error_class", ["network", "provider_5xx", "overloaded"])
def test_other_transient_errors_retry_like_a_timeout(runtime, error_class):
    run, ledger, sleeps, [outcome], recs = play(runtime, [Fail(error_class), Reply(GOOD)])
    assert outcome.ok and outcome.attempts == 2
    assert sleeps.waits == [0.5]


# --- a rate limit (429) -------------------------------------------------------------------


def test_a_429_waits_the_time_the_provider_names(runtime):
    script = [Fail("rate_limit", http_status=429, retry_after_s=7), Reply(GOOD)]
    run, ledger, sleeps, [outcome], recs = play(runtime, script)
    assert outcome.ok and outcome.attempts == 2
    assert sleeps.waits == [7]
    first, second = model_calls(recs)
    assert final(recs, first)["http_status"] == 429
    assert call_records(recs, second)[0]["backoff_ms"] == 7000


def test_a_429_with_no_wait_uses_the_default_wait(runtime):
    script = [Fail("rate_limit", http_status=429), Reply(GOOD)]
    run, ledger, sleeps, [outcome], recs = play(runtime, script)
    assert sleeps.waits == [2.0]


def test_a_429_that_asks_for_a_long_wait_fails_at_once(runtime):
    script = [Fail("rate_limit", http_status=429, retry_after_s=3600)]
    run, ledger, sleeps, [outcome], recs = play(runtime, script)
    assert (outcome.outcome, outcome.cause, outcome.attempts) == ("failed", "model_unavailable", 1)
    assert sleeps.waits == []
    assert_no_state_change(recs, ledger)


def test_three_429s_fail_the_request(runtime):
    script = [Fail("rate_limit", http_status=429, retry_after_s=1)] * 3
    run, ledger, sleeps, [outcome], recs = play(runtime, script)
    assert (outcome.outcome, outcome.attempts) == ("failed", 3)
    assert len(model_calls(recs)) == 3
    assert_no_state_change(recs, ledger)


# --- a reply cut off, empty or refused -----------------------------------------------------


def test_a_truncated_reply_gets_one_retry_with_a_larger_limit(runtime):
    run, ledger, sleeps, [outcome], recs = play(
        runtime, [Fail("truncated", tokens_in=90, cost_usd=0.0001), Reply(GOOD)]
    )
    assert outcome.ok and outcome.attempts == 2
    first, second = model_calls(recs)
    assert final(recs, first)["error_class"] == "truncated"
    assert final(recs, first)["cost_usd"] == pytest.approx(0.0001)
    assert run.dispatcher.model.requests[1].max_tokens == 400  # twice the first limit
    assert sleeps.waits == []


def test_a_second_truncated_reply_fails_the_request(runtime):
    run, ledger, sleeps, [outcome], recs = play(runtime, [Fail("truncated")] * 2)
    assert (outcome.outcome, outcome.cause, outcome.attempts) == ("failed", "model_unavailable", 2)
    assert len(model_calls(recs)) == 2
    assert_no_state_change(recs, ledger)


@pytest.mark.parametrize("error_class", ["empty", "refused"])
def test_an_empty_or_refused_reply_gets_one_retry(runtime, error_class):
    run, ledger, sleeps, [outcome], recs = play(runtime, [Fail(error_class)] * 2)
    assert (outcome.outcome, outcome.attempts) == ("failed", 2)
    assert_no_state_change(recs, ledger)


# --- a reply that fails its schema -----------------------------------------------------------


def test_invalid_json_gets_two_repairs_then_fails_schema_invalid(runtime):
    seen = []
    bad = Fail("schema_invalid", raw_text="Sure! here you go")
    run, ledger, sleeps, [outcome], recs = play(
        runtime, [bad, bad, bad], repair=repair_builder(seen)
    )
    assert (outcome.outcome, outcome.cause, outcome.attempts) == ("failed", "schema_invalid", 3)
    assert [n for _, _, n in seen] == [1, 2]
    assert seen[0] == (["$ | not_json"], "Sure! here you go", 1)
    calls = model_calls(recs)
    assert [call_records(recs, c)[0]["prompt_id"] for c in calls] == [
        "P-ROUTE",
        "P-REPAIR",
        "P-REPAIR",
    ]
    checks = controls(recs, "schema_check")
    assert [c["errors"] for c in checks] == [["$ | not_json"]] * 3
    assert all(c["ok"] is False for c in checks)
    end = request_end(recs, "req-20261201-0001")
    assert (end["outcome"], end["cause"]) == ("failed", "schema_invalid")
    assert_no_state_change(recs, ledger)
    # The reply text is never written to the trace.
    assert "Sure! here you go" not in run.trace_path.read_text()


def test_a_reply_that_breaks_the_schema_is_repaired(runtime):
    seen = []
    script = [Reply({"type": "fund_request", "confidence": 3}), Reply(GOOD)]
    run, ledger, sleeps, [outcome], recs = play(runtime, script, repair=repair_builder(seen))
    assert outcome.ok and outcome.attempts == 2
    assert outcome.content == GOOD
    assert seen[0][0] == ["$.confidence | out_of_range"]
    first, second = model_calls(recs)
    repair_call = call_records(recs, second)[0]
    # The first call completed: the repair links to it as a child, not as a retry.
    assert (repair_call["attempt"], repair_call["parent_call_id"]) == (2, first)
    assert "retry_of" not in repair_call or repair_call["retry_of"] is None
    assert [c["ok"] for c in controls(recs, "schema_check")] == [False, True]


def test_repairs_count_as_attempts_so_a_call_never_passes_three(runtime):
    script = [Fail("timeout"), Fail("schema_invalid", raw_text="x"), Reply({"type": 1})]
    run, ledger, sleeps, [outcome], recs = play(runtime, script, repair=repair_builder([]))
    assert (outcome.outcome, outcome.attempts) == ("failed", 3)
    assert max(call_records(recs, c)[0]["attempt"] for c in model_calls(recs)) == 3
    assert run.dispatcher.model.remaining == 0


# --- a bad key, no credit or a spending limit: never retried --------------------------------


@pytest.mark.parametrize(
    ("error_class", "status"), [("auth", 401), ("quota", 402), ("spending_limit", 402)]
)
def test_a_bad_key_fails_at_once_and_ends_the_run(runtime, error_class, status):
    script = [Fail(error_class, http_status=status)]
    run, ledger, sleeps, outcomes, recs = play(
        runtime, script, request_ids=("req-20261201-0001", "req-20261201-0002")
    )
    first, second = outcomes
    assert (first.outcome, first.cause, first.attempts, first.fatal) == (
        "failed",
        "model_unavailable",
        1,
        True,
    )
    assert second is None  # the run takes no more requests
    assert len(model_calls(recs)) == 1
    assert sleeps.waits == []
    end2 = request_end(recs, "req-20261201-0002")
    assert (end2["outcome"], end2["cause"]) == ("failed", "model_unavailable")
    starts = [r["request_id"] for r in controls(recs, "request_start")]
    assert starts == ["req-20261201-0001"]  # the refused request never started
    halted = controls(recs, "model_unavailable")
    assert len(halted) == 1 and halted[0]["error_class"] == error_class
    assert_no_state_change(recs, ledger)


def test_a_bad_request_is_not_retried(runtime):
    run, ledger, sleeps, [outcome], recs = play(runtime, [Fail("bad_request", http_status=400)])
    assert (outcome.outcome, outcome.attempts, outcome.fatal) == ("failed", 1, False)


# --- the circuit breaker ----------------------------------------------------------------------


def test_three_failed_requests_open_the_breaker_and_later_requests_make_no_call(runtime):
    ids = [f"req-20261201-000{n}" for n in range(1, 6)]
    script = [Fail("timeout")] * 9
    run, ledger, sleeps, outcomes, recs = play(runtime, script, request_ids=ids)
    assert [o.outcome if o else None for o in outcomes] == ["failed"] * 3 + [None, None]
    assert len(model_calls(recs)) == 9  # 3 requests x 3 attempts, none after the breaker
    breaker = controls(recs, "circuit_breaker")
    assert len(breaker) == 1
    b = breaker[0]
    assert (b["state"], b["consecutive_failures"], b["threshold"], b["request_id"]) == (
        "open",
        3,
        3,
        ids[2],
    )
    assert b["rule_ids"] == ["BUDGET-06"]
    for rid in ids[3:]:
        end = request_end(recs, rid)
        assert (end["outcome"], end["cause"], end["rule_ids"]) == (
            "failed",
            "budget",
            ["BUDGET-06"],
        )
        assert end["calls"] == 0
    # The breaker record comes after the third failed request and before the refused ones.
    seq_of = {r["request_id"]: r["seq"] for r in controls(recs, "request_end")}
    assert seq_of[ids[2]] < b["seq"] < seq_of[ids[3]]
    summary = controls(recs, "run_summary")[0]
    assert summary["breaker_opened"] is True
    assert summary["requests_by_outcome"] == {"failed": 5}
    assert_no_state_change(recs, ledger)


def test_schema_failures_count_toward_the_breaker(runtime):
    ids = [f"req-20261201-000{n}" for n in range(1, 5)]
    script = [Fail("schema_invalid", raw_text="no")] * 9
    run, ledger, sleeps, outcomes, recs = play(
        runtime, script, request_ids=ids, repair=repair_builder([])
    )
    assert [o.cause if o else None for o in outcomes] == ["schema_invalid"] * 3 + [None]
    assert len(controls(recs, "circuit_breaker")) == 1


def test_a_success_resets_the_streak(runtime):
    ids = [f"req-20261201-000{n}" for n in range(1, 6)]
    script = [Fail("timeout")] * 6 + [Reply(GOOD)] + [Fail("timeout")] * 6
    run, ledger, sleeps, outcomes, recs = play(runtime, script, request_ids=ids)
    assert [o.outcome if o else "ok" for o in outcomes] == [
        "failed",
        "failed",
        None,
        "failed",
        "failed",
    ]
    assert controls(recs, "circuit_breaker") == []


# --- a stop during the retries ------------------------------------------------------------


def test_a_stop_between_attempts_cancels_the_request_and_makes_no_more_calls(runtime):
    run, ledger = start(runtime, [Fail("timeout"), Reply(GOOD)])

    async def stop_on_sleep(seconds):
        run.request_stop("command")

    async def go():
        return await handle(run, ledger, "req-20261201-0001", stop_on_sleep)

    outcome = asyncio.run(go())
    run.finish()
    recs = records(run.trace_path)
    assert (outcome.outcome, outcome.cause) == ("cancelled", "stop")
    assert outcome.rule_ids == ("STOP-01",)
    calls = model_calls(recs)
    assert len(calls) == 2
    assert final(recs, calls[1])["state"] == "denied"
    assert run.dispatcher.model.calls == 1
    assert request_end(recs, "req-20261201-0001")["outcome"] == "cancelled"
    assert_no_state_change(recs, ledger)


def test_a_budget_denial_fails_the_request_with_the_rule(runtime):
    run, ledger = start(runtime, [Reply(GOOD, cost_usd=5.0)])

    async def go():
        return await handle(run, ledger, "req-20261201-0001", Sleeps())

    outcome = asyncio.run(go())
    run.finish("failed")
    recs = records(run.trace_path)
    assert (outcome.outcome, outcome.cause, outcome.rule_ids) == (
        "failed",
        "budget",
        ("BUDGET-01",),
    )
    assert run.dispatcher.model.calls == 0
    end = request_end(recs, "req-20261201-0001")
    assert end["rule_ids"] == ["BUDGET-01"]


# --- the policy comes from the rules file -----------------------------------------------------


def test_the_retry_policy_reads_the_rules_file():
    policy = RetryPolicy.from_rules(load_rules(SHIPPED))
    assert (policy.max_attempts, policy.repairs) == (3, 2)


def test_request_end_counts_the_cost_of_its_calls(runtime):
    script = [Fail("timeout", cost_usd=0.001), Reply(GOOD, cost_usd=0.002)]
    run, ledger, sleeps, [outcome], recs = play(runtime, script)
    end = request_end(recs, "req-20261201-0001")
    assert end["cost_usd"] == pytest.approx(0.003)
    assert end["calls"] == 2
    assert end["duration_ms"] >= 0
