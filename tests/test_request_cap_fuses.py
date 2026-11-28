"""A request that hits its own cost cap (BUDGET-10) ends that request and nothing else.

The cap is near the 99th percentile of the live costs, so a very long email in a script that
takes three bytes a character can reach it, because the bound on a call counts bytes. If those
denials counted toward the run fuses, six such emails would pause the whole agent (BUDGET-03,
BUDGET-11). They do not: the cap protects the run's budget from one request, and the request is
already stopped.
"""

import asyncio
from pathlib import Path

from handover.policy.rules import load_rules
from handover.runtime.stub_model import Reply, ScriptedModel
from handover.runtime.tools import ToolRegistry

from support.builders import model_call
from support.traces import controls, records

CONTROL_TEST = "BUDGET-10"
RULES = load_rules(Path(__file__).resolve().parents[1] / "rules" / "rules.yaml")
CAP = RULES.data.budgets.cost_cap_usd_per_request


def request_id(n: int) -> str:
    return f"req-20261201-{n:04d}"


def test_requests_that_hit_their_cap_do_not_pause_the_run(runtime):
    requests = RULES.data.budgets.total_denials_limit + 2
    # The stub bounds a call by the cost of its next scripted reply, so one spare reply stays
    # at the end: the second call of the last request is bounded by it and never runs.
    script = [Reply({"t": "a"}, cost_usd=CAP * 0.6) for _ in range(requests + 1)]
    run = runtime.start_run(model=ScriptedModel(script), tools=ToolRegistry(), rules=RULES)

    async def go():
        denied = []
        for n in range(1, requests + 1):
            first = await run.dispatch(model_call("one", request_id=request_id(n)))
            second = await run.dispatch(model_call("two", request_id=request_id(n)))
            assert first.ok
            denied.append(second)
        return denied

    denied = asyncio.run(go())

    assert all(d.state.value == "denied" and d.policy_rule == "BUDGET-10" for d in denied)
    assert run.dispatcher.paused is None
    assert run.accepting_requests
    run.finish()
    assert controls(records(run.trace_path), "run_paused") == []
