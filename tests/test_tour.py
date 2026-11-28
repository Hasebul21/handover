"""`handover tour`: named sets of scenes, one `tour_scene` record per scene, holds from a
scene-timing file, and a real run with a real stop issued by the tour script."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from handover.runtime.trace import read_trace
from handover.tour import SETS, Tour, TourError, load_holds, load_set

from support.portal import demo_workspace
from support.workspace import REPO, clean_env, command

SUBMISSION = ["A", "B1", "B2", "B3", "C1", "C2", "C3", "C4", "C5", "C6", "C7"]
SUBMISSION += ["D1", "D2", "E", "F1", "F2", "G"]
ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


def tour_workspace(root: Path) -> Path:
    demo_workspace(root)
    shutil.copytree(REPO / "tour", root / "tour")
    return root


def scene_records(root: Path) -> list[dict]:
    [path] = sorted((root / "traces").glob("control-tour-*.jsonl"))
    return [r for r in read_trace(path).records if r["control"] == "tour_scene"]


def test_the_dry_run_of_the_submission_set_prints_all_17_tour_scene_records_in_order(tmp_path):
    root = tour_workspace(tmp_path)
    done = subprocess.run(
        command("tour", "--set", "submission", "--dry-run"),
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
    assert [r["control"] for r in printed] == ["tour_scene"] * 17
    assert [r["scene_id"] for r in printed] == SUBMISSION
    assert all(ISO_UTC.match(r["at"]) and r["dry_run"] for r in printed)
    # The same records, hash-chained, are in the tour's control trace.
    assert [r["scene_id"] for r in scene_records(root)] == SUBMISSION
    # A dry run runs no agent and touches no mailbox.
    assert not list((root / "traces").glob("run-*.jsonl"))
    assert not list((root / "mailbox" / "inbox").glob("*.json"))


def test_scenes_b1_to_b3_are_one_live_run_with_no_finished_run_label():
    scenes = {s["scene_id"]: s for s in load_set(REPO, "submission")["scenes"]}
    assert [scenes[s]["kind"] for s in ("B1", "B2", "B3")] == ["unattended", "continue", "continue"]
    assert {scenes[s]["scenario_id"] for s in ("B1", "B2", "B3")} == {"S-FUND-01"}
    assert all(not scenes[s].get("finished_run") for s in ("B1", "B2", "B3"))
    assert scenes["B3"]["wait_for_end"] is True
    # A prepared run carries the "finished run" label. A live, confirm or date scene never does.
    assert all(s.get("finished_run") for s in scenes.values() if s["kind"] == "montage")
    assert not any(s.get("finished_run") for s in scenes.values() if s["kind"] != "montage")
    assert [scenes[s]["kind"] for s in ("C5", "C6", "C7")] == ["live", "confirm", "advance_date"]
    assert scenes["D2"]["kind"] == "harness" and scenes["D2"]["scenario_id"] == "S-SEC-06"
    assert scenes["E"]["kind"] == "stop" and "tour script" in scenes["E"]["caption"]
    assert sum(s["seconds"] for s in scenes.values()) == pytest.approx(173.9)


def test_every_set_loads_with_its_scene_count():
    counts = {p.stem: len(load_set(REPO, p.stem)["scenes"]) for p in (REPO / SETS).glob("*.json")}
    assert counts["submission"] == 17 and counts["full"] == 50
    assert {"fund", "leave", "info", "report", "meeting"} <= set(counts)
    with pytest.raises(TourError, match="no tour set"):
        load_set(REPO, "nothing")


def test_no_tracked_tour_file_names_a_private_folder():
    for path in (REPO / "tour").rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8").lower()
            # Split, so this file does not name them either.
            assert "." + "private" not in text and "demo" + "-kit" not in text, path


def test_a_scene_is_held_at_least_as_long_as_its_narration_clip(tmp_path):
    root = tour_workspace(tmp_path)
    (root / "tour" / "sets" / "short.json").write_text(
        json.dumps(
            {
                "set": "short",
                "scenes": [
                    {"scene_id": "A", "seconds": 2, "kind": "rest", "page": "chatbot"},
                    {"scene_id": "B", "seconds": 5, "kind": "rest", "page": "safety"},
                ],
            }
        )
    )
    timing = tmp_path / "scene-timing.json"
    timing.write_text(
        json.dumps({"scenes": [{"scene": "A", "seconds": 3.5}, {"scene": "B", "seconds": 1.2}]})
    )
    assert load_holds(timing) == {"A": 3.5, "B": 1.2}
    now = [0.0]
    slept = []

    def sleep(seconds):
        slept.append(round(seconds, 2))
        now[0] += seconds

    lines = []
    tour = Tour(
        root,
        "short",
        hold_file=timing,
        reset=False,
        out=lines.append,
        sleep=sleep,
        clock=lambda: now[0],
    )
    tour.prepare = lambda scenes: None
    assert tour.run() == 0
    assert slept == [3.5, 5.0]
    assert [r["seconds"] for r in scene_records(root)] == [3.5, 5.0]
    assert lines[-1] == "tour finished"


def test_a_real_tour_runs_the_unattended_scene_and_issues_a_real_stop(tmp_path):
    root = tour_workspace(tmp_path)
    (root / "tour" / "sets" / "mini.json").write_text(
        json.dumps(
            {
                "set": "mini",
                "scenes": [
                    {
                        "scene_id": "B1",
                        "seconds": 0.2,
                        "kind": "unattended",
                        "scenario_id": "S-FUND-01",
                        "page": "chatbot",
                    },
                    {
                        "scene_id": "B3",
                        "seconds": 0.2,
                        "kind": "continue",
                        "scenario_id": "S-FUND-01",
                        "page": "chatbot",
                        "wait_for_end": True,
                    },
                    {
                        "scene_id": "E",
                        "seconds": 0.2,
                        "kind": "stop",
                        "queue": ["S-FUND-04", "S-LEAVE-03", "S-INFO-01"],
                        "stop_on_route": "fund_request",
                        "min_queued": 1,
                        "page": "chatbot",
                        "caption": "Real stop issued by the tour script.",
                    },
                    {
                        "scene_id": "F1",
                        "seconds": 0.2,
                        "kind": "trace",
                        "of": "S-FUND-01",
                        "page": "safety",
                    },
                ],
            }
        )
    )
    done = subprocess.run(
        command("tour", "--set", "mini", "--model", "stub", "--portal", ""),
        cwd=root,
        env=clean_env(),
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip().splitlines()[-1] == "tour finished"
    scenes = scene_records(root)
    assert [r["scene_id"] for r in scenes] == ["B1", "B3", "E", "F1"]
    assert not scenes[0]["finished_run"] and not scenes[1]["finished_run"]
    fund_run = scenes[3]["view"]["trace_run"]
    records = read_trace(root / "traces" / f"{fund_run}.jsonl").records
    [end] = [r for r in records if r.get("control") == "request_end"]
    assert end["outcome"] == "completed"
    [note] = [
        r
        for r in read_trace(sorted((root / "traces").glob("control-tour-*.jsonl"))[0]).records
        if r["control"] == "tour_note"
    ]
    stopped = read_trace(root / "traces" / f"{note['stopped_run_id']}.jsonl").records
    [requested] = [r for r in stopped if r.get("control") == "stop_requested"]
    assert requested["source"] == "tour" and requested["active_call_ids"]
    # The stop always has queued calls behind the active one, and cancels them.
    assert requested["queued_call_ids"], "the stop found nothing queued"
    [acknowledged] = [r for r in stopped if r.get("control") == "stop_acknowledged"]
    assert acknowledged["final_states"].get("cancelled", 0) >= 2
    assert stopped[-1]["control"] == "run_summary" and stopped[-1]["outcome"] == "stopped"
    assert note["stop_latency_ms"] is not None and note["stop_latency_ms"] < 2000
    # The fund read was in flight; the information update behind it never started.
    assert list((root / "mailbox" / "inbox").glob("*-1301.json"))
