"""The report heartbeat on the Reports page.

The loop keeps a heartbeat in the report store: when it last checked for a scheduled
report, and the last successful scheduled run. `handover run` prints it. The Reports page
shows the same two facts as one line, with the run ID linked to its trace on the Safety
page, and the live feed moves the line when the heartbeat changes. The read model and its
route are GET only.
"""

import re

import pytest
import yaml
from fastapi.routing import APIRoute

from handover.agent.report_store import ReportStore
from handover.cli import heartbeat_line
from handover.portal.reports import report_heartbeat
from handover.portal.viewer import Forbidden, viewer_for
from handover.portal.workspace import Workspace
from handover.state import AgentState
from handover.web.app import LiveFeed, create_app

from support.portal import portal_client
from support.workspace import REPO, make_workspace, run_cli

STATIC = REPO / "src" / "handover" / "web" / "static"
HR = "E021"


def set_today(root, day: str) -> None:
    path = root / "rules" / "rules.yaml"
    data = yaml.safe_load(path.read_text())
    data["clock"]["today"] = day
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def once(root):
    done = run_cli(root, "run", "--once", "--model", "stub")
    assert done.returncode == 0, done.stderr
    return done


def stored(root) -> dict:
    state = AgentState.create(root / "data" / "agent_state.db")
    try:
        return ReportStore(state).heartbeat()
    finally:
        state.close()


@pytest.fixture
def none_yet(tmp_path):
    """The loop has checked once, with no month to build: no successful scheduled run."""
    root = make_workspace(tmp_path)
    set_today(root, "2026-11-30")
    return root, once(root)


@pytest.fixture
def after_a_run(tmp_path):
    root = make_workspace(tmp_path)
    set_today(root, "2026-11-30")
    once(root)
    set_today(root, "2026-12-01")
    return root, once(root)


def hr(root):
    return viewer_for(Workspace.at(root), HR)


# --- the read model ---------------------------------------------------------------------


def test_with_no_successful_scheduled_run_the_line_says_so_in_the_words_of_the_terminal(none_yet):
    root, done = none_yet
    beat = report_heartbeat(Workspace.at(root), hr(root))
    assert beat["last_success_at"] is None and beat["run"] is None
    assert beat["last_check_at"]
    assert beat["line"] == heartbeat_line(stored(root))
    assert beat["line"].startswith("report heartbeat: no successful scheduled report run yet")
    assert beat["line"] in done.stdout


def test_after_a_scheduled_run_the_line_gives_the_check_the_run_and_the_month(after_a_run):
    root, done = after_a_run
    beat = report_heartbeat(Workspace.at(root), hr(root))
    saved = stored(root)
    assert beat["last_check_at"] == saved["last_check_at"]
    assert beat["last_success_run_id"] == saved["last_success_run_id"]
    assert beat["last_success_month"] == "2026-11"
    assert beat["last_success_at"] == saved["last_success_at"]
    assert beat["line"] == heartbeat_line(saved)
    assert saved["last_success_run_id"] in beat["line"] and "2026-11" in beat["line"]
    assert beat["run"] == {
        "run_id": saved["last_success_run_id"],
        "trace": f"/api/portal/runs/{saved['last_success_run_id']}/trace",
        "page": "safety",
    }


def test_the_page_and_handover_run_give_the_same_values(after_a_run):
    root, done = after_a_run
    beat = report_heartbeat(Workspace.at(root), hr(root))
    printed = next(line for line in done.stdout.splitlines() if "report heartbeat:" in line)
    assert printed == beat["line"]
    match = re.search(r"scheduled run (run-\d+-\d+) for (\d{4}-\d{2}) at (\S+) ", printed)
    assert match
    assert (match.group(1), match.group(2), match.group(3)) == (
        beat["last_success_run_id"],
        beat["last_success_month"],
        beat["last_success_at"],
    )


def test_an_employee_does_not_get_the_heartbeat(none_yet):
    root, _ = none_yet
    employee = viewer_for(Workspace.at(root), "E011")
    with pytest.raises(Forbidden):
        report_heartbeat(Workspace.at(root), employee)


def test_before_the_loop_has_ever_run_the_line_still_says_none_yet(tmp_path):
    root = make_workspace(tmp_path)
    beat = report_heartbeat(Workspace.at(root), hr(root))
    assert beat["last_check_at"] is None and beat["run"] is None
    assert beat["line"].startswith("report heartbeat: no successful scheduled report run yet")


# --- the route --------------------------------------------------------------------------


def test_the_route_is_a_get_under_the_portal_prefix_and_adds_no_write_route(none_yet):
    root, _ = none_yet
    app = create_app(Workspace.at(root), act_as=HR)
    routes = [r for r in app.routes if isinstance(r, APIRoute) and "heartbeat" in r.path]
    assert [r.path for r in routes] == ["/api/portal/reports/heartbeat"]
    assert routes[0].methods <= {"GET", "HEAD"}
    with portal_client(app) as box:
        body = box.get("/api/portal/reports/heartbeat").json()
        assert body["line"] == heartbeat_line(stored(root))
        for method in ("post", "put", "patch", "delete"):
            assert getattr(box, method)("/api/portal/reports/heartbeat").status_code in (404, 405)


def test_the_route_is_for_hr_users_only(none_yet):
    root, _ = none_yet
    with portal_client(create_app(Workspace.at(root), act_as="E011")) as box:
        assert box.get("/api/portal/reports/heartbeat").status_code == 403


# --- the live feed ----------------------------------------------------------------------


def heartbeat_events(feed, who):
    return [e for e in feed.poll(who) if e[0] == "heartbeat"]


def test_the_feed_sends_the_heartbeat_when_it_changes_and_not_before(none_yet):
    root, _ = none_yet
    ws = Workspace.at(root)
    feed = LiveFeed(ws, None)
    feed.prime()
    assert heartbeat_events(feed, hr(root)) == []
    state = AgentState.create(root / "data" / "agent_state.db")
    try:
        ReportStore(state).succeeded(
            {
                "finished_at": "2026-12-01T09:00:00+06:00",
                "run_id": "run-20261201-0007",
                "month": "2026-11",
            }
        )
    finally:
        state.close()
    [(name, data, _)] = heartbeat_events(feed, hr(root))
    assert data["last_success_run_id"] == "run-20261201-0007"
    assert data["line"].startswith(
        "report heartbeat: last successful scheduled run run-20261201-0007"
    )
    assert heartbeat_events(feed, hr(root)) == []


def test_when_the_sandbox_date_enters_december_the_feed_moves_the_line(none_yet):
    root, _ = none_yet
    feed = LiveFeed(Workspace.at(root), None)
    feed.prime()
    before = report_heartbeat(Workspace.at(root), hr(root))["line"]
    assert "no successful scheduled report run yet" in before
    set_today(root, "2026-12-01")
    once(root)
    [(_, data, _)] = heartbeat_events(feed, hr(root))
    assert data["last_success_month"] == "2026-11"
    assert data["line"] != before and data["line"] == heartbeat_line(stored(root))


def test_an_employee_connection_never_gets_the_heartbeat(none_yet):
    root, _ = none_yet
    ws = Workspace.at(root)
    feed = LiveFeed(ws, None)
    feed.prime()
    state = AgentState.create(root / "data" / "agent_state.db")
    try:
        ReportStore(state).beat()
        ReportStore(state).succeeded(
            {
                "finished_at": "2026-12-01T09:00:00+06:00",
                "run_id": "run-20261201-0008",
                "month": "2026-11",
            }
        )
    finally:
        state.close()
    assert heartbeat_events(feed, viewer_for(ws, "E011")) == []


# --- the page ---------------------------------------------------------------------------


def test_the_reports_page_has_one_heartbeat_line_with_its_run_linked_to_the_safety_trace():
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    reports = page[page.index("page === 'reports'") : page.index("<!-- ============ Safety")]
    assert reports.count('id="heartbeat-line"') == 1
    line = reports[reports.index('id="heartbeat-line"') :]
    line = line[: line.index("</p>") + 4]
    assert "x-text" in line and "heartbeat" in line
    assert "openTrace(heartbeat.run.run_id)" in line
    script = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'addEventListener("heartbeat"' in script
    assert "/api/portal/reports/heartbeat" in script
