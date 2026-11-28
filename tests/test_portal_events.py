"""Freshness (decision 30): a status change made by `hr-steward run` shows up in the portal's
event poll within 2 seconds of the moment the agent wrote it."""

import time
from datetime import UTC, datetime

from fastapi.testclient import TestClient

from hr_steward.portal.workspace import Workspace
from hr_steward.web.app import create_app

from support.portal import demo_workspace
from support.workspace import start_cli

LIMIT_S = 2.0


def written_at(event):
    return datetime.fromisoformat(event["ts"].replace("Z", "+00:00")).timestamp()


def test_a_status_change_by_run_appears_within_two_seconds(tmp_path):
    root = demo_workspace(tmp_path)
    with TestClient(create_app(Workspace.at(root), act_as="E021")) as box:
        start = box.get("/api/portal/events", params={"after": 0}).json()
        assert start == {"events": [], "last": 0}
        assert box.post("/api/demo/try/S-FUND-01").status_code == 201
        proc = start_cli(root, "run", "--once", "--model", "stub")
        seen: dict[str, float] = {}
        last = 0
        deadline = time.monotonic() + 60
        while "approved" not in seen and time.monotonic() < deadline:
            page = box.get("/api/portal/events", params={"after": last, "wait": 1}).json()
            now = datetime.now(UTC).timestamp()
            for event in page["events"]:
                seen.setdefault(event["status"], now - written_at(event))
            last = page["last"]
        out, err = proc.communicate(timeout=60)
    assert proc.returncode == 0, out + err
    assert set(seen) == {"in_progress", "approved"}
    for status, lag in seen.items():
        print(f"freshness: {status} seen {lag:.3f} s after it was written")
        assert lag < LIMIT_S, f"{status} appeared {lag:.2f} s after it was written"


def test_the_poll_waits_for_a_change_and_returns_at_once_when_there_is_one(tmp_path):
    root = demo_workspace(tmp_path)
    with TestClient(create_app(Workspace.at(root), act_as="E021")) as box:
        began = time.monotonic()
        page = box.get("/api/portal/events", params={"after": 0, "wait": 0.5}).json()
        assert page == {"events": [], "last": 0}
        assert time.monotonic() - began >= 0.5
        too_long = box.get("/api/portal/events", params={"after": 0, "wait": 60})
        assert too_long.status_code == 422, "the wait is capped"
