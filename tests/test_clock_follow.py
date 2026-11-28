"""The sandbox date can move while the agent and the portal run.

The loop reads the date from the rules file's `clock` section on every poll, so a date moved
into a new month starts the previous month's report by itself, with no restart. The portal
reads it the same way, so its header shows the new date. Nothing else in the rules file is
read again: only the clock."""

import time

import yaml

from handover.agent.report_store import ReportStore
from handover.portal.workspace import Workspace
from handover.state import AgentState

from support.workspace import make_workspace, start_cli


def set_today(root, day: str) -> None:
    path = root / "rules" / "rules.yaml"
    data = yaml.safe_load(path.read_text())
    data["clock"]["today"] = day
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def heartbeat(root) -> dict:
    state = AgentState.create(root / "data" / "agent_state.db")
    try:
        return ReportStore(state).heartbeat()
    finally:
        state.close()


def test_a_running_loop_starts_the_report_when_the_date_moves_into_a_new_month(tmp_path):
    root = make_workspace(tmp_path)
    set_today(root, "2026-11-30")
    proc = start_cli(root, "run", "--model", "stub", "--poll-interval", "0.2")
    try:
        deadline = time.monotonic() + 30
        while not heartbeat(root).get("last_check_at"):
            assert time.monotonic() < deadline, "the loop never checked for a report"
            time.sleep(0.1)
        assert heartbeat(root).get("last_success_at") is None
        set_today(root, "2026-12-01")
        deadline = time.monotonic() + 60
        while heartbeat(root).get("last_success_month") != "2026-11":
            assert proc.poll() is None, "the loop ended"
            assert time.monotonic() < deadline, "the loop did not start the November report"
            time.sleep(0.2)
    finally:
        proc.terminate()
        proc.communicate(timeout=60)


def test_the_portal_reads_the_new_date_without_a_restart(tmp_path):
    root = make_workspace(tmp_path)
    set_today(root, "2026-11-30")
    ws = Workspace.at(root)
    assert ws.today().isoformat() == "2026-11-30"
    set_today(root, "2026-12-01")
    assert ws.today().isoformat() == "2026-12-01"


def test_only_the_clock_is_read_again_not_the_rest_of_the_rules(tmp_path):
    root = make_workspace(tmp_path)
    ws = Workspace.at(root)
    before = ws.rules().data.budgets.max_steps_per_run
    path = root / "rules" / "rules.yaml"
    data = yaml.safe_load(path.read_text())
    data["budgets"]["max_steps_per_run"] = before + 1
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    assert ws.rules().data.budgets.max_steps_per_run == before
