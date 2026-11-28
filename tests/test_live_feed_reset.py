"""A page that reconnects with a status number from before a reset must still get the
events written after it. A reset seeds the agent database again, so its event numbers start
over at 1; the page keeps the highest number it saw."""

from handover.portal.viewer import viewer_for
from handover.portal.workspace import Workspace
from handover.web.app import LiveFeed

from support.portal import run_all, scenario_workspace


def test_events_after_a_reset_reach_a_page_that_remembers_a_higher_number(tmp_path):
    root = scenario_workspace(tmp_path, ["S-FUND-01"])
    run_all([root])
    ws = Workspace.at(root)
    who = viewer_for(ws, "E021")
    feed = LiveFeed(ws, 500)  # the number the page saw before the reset
    feed.prime()
    sent = [e for e in feed.poll(who) if e[0] == "status"]
    assert [e[1]["status"] for e in sent] == ["in_progress", "approved"]


def test_a_feed_that_is_up_to_date_does_not_repeat_events(tmp_path):
    root = scenario_workspace(tmp_path, ["S-FUND-01"])
    run_all([root])
    ws = Workspace.at(root)
    who = viewer_for(ws, "E021")
    feed = LiveFeed(ws, None)
    feed.prime()
    assert [e for e in feed.poll(who) if e[0] == "status"] == []
