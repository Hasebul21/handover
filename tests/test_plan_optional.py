"""Optional read steps (Step 8): a read that keeps failing after its retries is skipped, and
the plan goes on. The monthly report needs it, so one timed-out batch of attendance reads
becomes data gaps and never ends the report. A write is never optional, a stop still
ends the plan, and a progress callback sees every step that finished, failed or not.
"""

import asyncio

from test_plan import RID, FlakyRead, _no_sleep, start

from hr_steward.runtime.plan import Plan, PlanStep, run_plan

from support.traces import controls, records


def reads(*optional: bool) -> Plan:
    return Plan(
        RID,
        "fund_request",
        "fund",
        tuple(
            PlanStep(
                "get_fund_balance", {"employee_id": f"E01{n}"}, "Read.", attempts=2, optional=flag
            )
            for n, flag in enumerate(optional)
        ),
    )


def test_an_optional_read_that_keeps_failing_is_skipped_and_the_plan_goes_on(runtime):
    flaky = FlakyRead(failures=2, error_class="timeout")  # the first step fails twice
    run, _ = start(runtime, get_fund_balance=flaky)
    seen = []

    result = asyncio.run(
        run_plan(
            run.dispatcher,
            reads(True, True),
            queue_limit=5,
            sleep=_no_sleep,
            progress=lambda n, r: seen.append((n, r.ok)),
        )
    )
    run.finish()

    assert result.stopped_at is None and result.completed
    assert result.skipped == (1,)
    assert 1 not in result.data and 2 in result.data
    assert seen == [(1, False), (2, True)]
    end = controls(records(run.trace_path), "plan_end")[0]
    assert end["skipped"] == [1] and end["steps_done"] == 1


def test_a_read_that_is_not_optional_still_stops_the_plan(runtime):
    flaky = FlakyRead(failures=2, error_class="timeout")
    run, _ = start(runtime, get_fund_balance=flaky)
    result = asyncio.run(
        run_plan(run.dispatcher, reads(False, True), queue_limit=5, sleep=_no_sleep)
    )
    run.finish()
    assert result.stopped_at == 1 and result.skipped == ()


def test_a_write_step_marked_optional_still_stops_the_plan(runtime):
    flaky = FlakyRead(failures=1, error_class="timeout")
    run, _ = start(runtime, append_fund_ledger=flaky)
    plan = Plan(
        RID,
        "fund_request",
        "fund",
        (
            PlanStep("append_fund_ledger", {"employee_id": "E011"}, "Write.", optional=True),
            PlanStep("get_fund_balance", {"employee_id": "E011"}, "Read."),
        ),
    )
    result = asyncio.run(run_plan(run.dispatcher, plan, queue_limit=5, sleep=_no_sleep))
    run.finish()
    assert result.stopped_at == 1 and result.skipped == ()
