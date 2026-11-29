"""The tour's date move never writes a tracked file.

Scene C7 moves the sandbox date into the next month. It used to write the new date into
rules/rules.yaml and put the old text back when the tour ended, so a tour that was stopped
by a signal left the tracked rules file changed. The moved date now lives in data/clock.yaml,
a run-time file that git ignores. The loop and the portal read it before the rules file's
`clock` section, and the tour removes it when it ends; a reset removes it too."""

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import yaml
from test_tour_hardening import FakeTime, heartbeat, scene, tour_root

from handover.portal.workspace import Workspace

from support.workspace import REPO, clean_env, command

SETS = Path("tour") / "sets"


def git(root: Path, *args: str) -> str:
    env = {**clean_env(), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@acme.example"}
    env |= {"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@acme.example"}
    done = subprocess.run(
        ["git", *args], cwd=root, env=env, capture_output=True, text=True, check=True
    )
    return done.stdout


def tracked_root(tmp_path: Path) -> Path:
    """A tour workspace that is a git repository with the project's ignore rules, every file
    in it committed, so `git status` shows what a tour changes."""
    root = tour_root(tmp_path)
    shutil.copy2(REPO / ".gitignore", root / ".gitignore")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "workspace")
    return root


def changed_tracked(root: Path) -> str:
    return git(root, "status", "--porcelain", "--untracked-files=no")


def write_set(root: Path, name: str, scenes: list[dict]) -> None:
    import json

    (root / SETS / f"{name}.json").write_text(json.dumps({"set": name, "scenes": scenes}))


def test_the_date_move_writes_a_run_time_file_and_not_the_rules_file(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from handover.portal import reports
    from handover.tour import Tour

    root = tour_root(tmp_path)
    rules = root / "rules" / "rules.yaml"
    original = rules.read_bytes()
    moved = root / "data" / "clock.yaml"
    fake = FakeTime()
    monkeypatch.setattr(reports, "read_mark", lambda ws, name: "2026-11")
    monkeypatch.setattr(
        reports,
        "read_heartbeat",
        lambda ws: (
            {"last_success_run_id": "run-2", "last_success_month": "2026-12"}
            if moved.is_file()
            else {}
        ),
    )
    tour = Tour(
        root, "x", model="stub", portal=None, reset=False, sleep=fake.sleep, clock=fake.clock
    )
    tour.loop = SimpleNamespace(poll=lambda: None, stderr=None)
    note = tour.advance_date(deadline=0.0)
    assert note["moved_to"] == "2027-01-01"
    assert rules.read_bytes() == original, "the tour wrote the tracked rules file"
    assert yaml.safe_load(moved.read_text())["today"] == "2027-01-01"
    assert Workspace.at(root).today().isoformat() == "2027-01-01"


def test_a_full_tour_with_a_date_move_leaves_no_tracked_file_changed(tmp_path):
    root = tracked_root(tmp_path)
    write_set(
        root,
        "date",
        [scene("S", "start"), scene("AUTO", "advance_date", page="reports", seconds=1.0)],
    )
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "set")
    done = subprocess.run(
        command("tour", "--set", "date", "--model", "stub", "--portal", ""),
        cwd=root,
        env=clean_env(),
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert heartbeat(root)["last_success_month"] == "2026-12"
    assert changed_tracked(root) == ""
    assert not (root / "data" / "clock.yaml").exists(), "the moved date outlived the tour"
    assert Workspace.at(root).today().isoformat() == "2026-12-01"


def test_a_tour_stopped_by_sigterm_after_the_date_move_leaves_no_tracked_file_changed(tmp_path):
    root = tracked_root(tmp_path)
    write_set(
        root,
        "date",
        [
            scene("S", "start"),
            scene("AUTO", "advance_date", page="reports", seconds=1.0),
            scene("HOLD", "rest", page="reports", seconds=120.0),
        ],
    )
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "set")
    proc = subprocess.Popen(
        command("tour", "--set", "date", "--model", "stub", "--portal", ""),
        cwd=root,
        env=clean_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 240
        while heartbeat(root).get("last_success_month") != "2026-12":
            assert proc.poll() is None, proc.communicate()
            assert time.monotonic() < deadline, "the report never finished"
            time.sleep(0.2)
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=60)
    finally:
        if proc.poll() is None:
            os.kill(proc.pid, signal.SIGKILL)
            proc.communicate(timeout=30)
    assert changed_tracked(root) == "", "a stopped tour left a tracked file changed"


def test_a_reset_removes_a_moved_date_that_a_killed_tour_left_behind(tmp_path):
    from handover.web.actions import reset

    root = tour_root(tmp_path)
    (root / "data" / "clock.yaml").write_text('mode: fixed\ntoday: "2027-01-01"\n')
    ws = Workspace.at(root)
    assert ws.today().isoformat() == "2027-01-01"
    reset(ws)
    assert not (root / "data" / "clock.yaml").exists()
    assert Workspace.at(root).today().isoformat() == "2026-12-01"


def test_an_unreadable_run_time_clock_falls_back_to_the_rules_file(tmp_path):
    root = tour_root(tmp_path)
    (root / "data" / "clock.yaml").write_text("today: [not a date\n")
    assert Workspace.at(root).today().isoformat() == "2026-12-01"
