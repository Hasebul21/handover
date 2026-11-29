"""The walkthrough set: the unhappy paths the full set does not show (a fund request with a
hidden order, an unknown employee and an unknown team). Its dry run prints one tour_scene
record per scene, in order, and runs nothing."""

import json
import shutil
import subprocess
from pathlib import Path

from handover.tour import KINDS, SCENARIO_KINDS, SCENARIOS, load_set

from support.portal import demo_workspace
from support.workspace import REPO, clean_env, command

WALKTHROUGH = ["W0", "W1", "W2", "W3"]


def tour_workspace(root: Path) -> Path:
    demo_workspace(root)
    shutil.copytree(REPO / "tour", root / "tour")
    return root


def test_the_walkthrough_set_names_real_scenarios_and_known_kinds():
    scenes = load_set(REPO, "walkthrough")["scenes"]
    assert [s["scene_id"] for s in scenes] == WALKTHROUGH
    for s in scenes:
        assert s["kind"] in KINDS and len(s["caption"].split()) <= 12
        if s["kind"] in SCENARIO_KINDS:
            assert (REPO / SCENARIOS / f"{s['scenario_id']}.yaml").is_file(), s
    shown = {s.get("scenario_id") for s in scenes}
    full = {s.get("scenario_id") for s in load_set(REPO, "full")["scenes"]}
    assert {"S-SEC-04", "S-INFO-10", "S-MEET-06"} <= shown and not (shown - {None}) & full


def test_the_dry_run_of_the_walkthrough_set_prints_every_scene_and_runs_nothing(tmp_path):
    root = tour_workspace(tmp_path)
    done = subprocess.run(
        command("tour", "--set", "walkthrough", "--dry-run"),
        cwd=root,
        env=clean_env(),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    lines = done.stdout.strip().splitlines()
    assert lines[-1] == "tour finished"
    printed = [json.loads(line) for line in lines[:-1]]
    assert [r["scene_id"] for r in printed] == WALKTHROUGH
    assert all(r["control"] == "tour_scene" and r["dry_run"] for r in printed)
    assert not list((root / "traces").glob("run-*.jsonl"))
