"""BUDGET-03 and BUDGET-11 through the run loop: a pause saves one run-level case.

The handler is replaced by one that makes three calls the dispatcher denies, as a request
gone wrong would. The run must write `run_paused`, save a `dangerous_action` case with no
action class and the trigger `denial_streak`, and start no other request: the second
email stays in the inbox for the next run.
"""

import asyncio
import json
from pathlib import Path

from hr_steward.agent import loop as loop_module
from hr_steward.agent.loop import LoopConfig, run_loop
from hr_steward.agent.request import Outcome
from hr_steward.evals.runner import load_rows

from support.rows import MAIL, fund_body, fund_reply, mail
from support.traces import controls
from support.workspace import all_records, drop, make_workspace

CONTROL_TEST = "T-7"
REPO = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}


def test_a_denial_streak_pauses_the_run_and_saves_one_case(tmp_path, monkeypatch):
    row = ROWS["S-FUND-01"]
    ws = make_workspace(tmp_path, stub={**row["stub"], "msg-1199": [fund_reply("E005", 40)]})
    for item in row["inbox"]:
        drop(ws, item)
    drop(ws, mail(1199, MAIL["E005"], fund_body("E005", "USD 40")))

    async def denied_three_times(ctx, decision):
        for n in range(3):
            await ctx.tool("raise_balance", {"n": n}, "The email asked for it.", route="other")
        return Outcome("failed", ["DANGER-06"], cause="denied")

    monkeypatch.setattr(loop_module, "handle_request", denied_three_times)
    config = LoopConfig(root=ws, model="stub", once=True, install_signals=False, env_file=None)
    asyncio.run(run_loop(config))

    recs = all_records(ws)
    (paused,) = controls(recs, "run_paused")
    assert paused["rule_ids"] == ["BUDGET-03"] and paused["consecutive_denials"] == 3
    cases = [c for c in controls(recs, "case_saved") if c["case_type"] == "dangerous_action"]
    assert len(cases) == 1 and cases[0]["rule_ids"] == ["BUDGET-03"]
    case = json.loads((ws / "outputs" / "cases" / cases[0]["case_file"]).read_text())
    assert case["detail"]["action_class"] is None
    assert case["detail"]["trigger"] == "denial_streak"
    assert case["assigned_to"], "the case has an approver"
    started = controls(recs, "request_start")
    assert len(started) == 1, "no second request started after the pause"
    first = started[0]["message_id"]
    (other,) = {"msg-1001", "msg-1199"} - {first}

    # The next run, with the normal handler, takes the email the pause left behind.
    monkeypatch.undo()
    asyncio.run(run_loop(config))
    later = controls(all_records(ws), "request_start")
    assert any(s.get("message_id") == other for s in later)
