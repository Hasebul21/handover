"""The portal page's own script, run under node with a stand-in for the browser.

The page shows and never decides, but how it shows has faults a server test cannot see: a
scene that shows the wrong run, or an element that stays out of frame. These tests load
`app.js` as it is, feed it scenes, and read what it did."""

import json
import shutil
import subprocess

import pytest

from support.workspace import REPO

STATIC = REPO / "src" / "handover" / "web" / "static"
HARNESS = REPO / "tests" / "support" / "portal_harness.mjs"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def drive(**spec):
    done = subprocess.run(
        [NODE, str(HARNESS), str(STATIC / "app.js")],
        input=json.dumps(spec),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def run_view(run_id, **extra):
    return {"run_id": run_id, "cards": [], "changes": [], "live": False, **extra}


# --- a scene shows the run of its own scenario ------------------------------------------


def test_a_scene_with_a_run_shows_that_run_and_not_the_newest_one():
    out = drive(
        api={
            "/api/portal/runs/run-20261128-0003": run_view("run-20261128-0003"),
            "/api/portal/runs/current": run_view("run-20261128-0009"),
        },
        steps=[
            [
                "applyScene",
                {
                    "scene_id": "C1",
                    "kind": "montage",
                    "page": "chatbot",
                    "view": {"run_id": "run-20261128-0003"},
                },
            ],
        ],
        pick=["run.run_id"],
    )
    assert out["state"]["run.run_id"] == "run-20261128-0003"


def test_the_run_stays_while_the_page_refreshes_and_goes_when_a_scene_has_no_run():
    out = drive(
        api={
            "/api/portal/runs/run-20261128-0003": run_view("run-20261128-0003"),
            "/api/portal/runs/current": run_view("run-20261128-0009"),
        },
        steps=[
            [
                "applyScene",
                {
                    "scene_id": "D1",
                    "kind": "montage",
                    "page": "chatbot",
                    "view": {"run_id": "run-20261128-0003"},
                },
            ],
            ["refresh"],
            ["loadRun"],
        ],
        pick=["run.run_id"],
    )
    assert out["state"]["run.run_id"] == "run-20261128-0003"
    out = drive(
        api={
            "/api/portal/runs/run-20261128-0003": run_view("run-20261128-0003"),
            "/api/portal/runs/current": run_view("run-20261128-0009"),
        },
        steps=[
            [
                "applyScene",
                {
                    "scene_id": "D1",
                    "kind": "montage",
                    "page": "chatbot",
                    "view": {"run_id": "run-20261128-0003"},
                },
            ],
            ["applyScene", {"scene_id": "E", "kind": "stop", "page": "chatbot"}],
        ],
        pick=["run.run_id"],
    )
    assert out["state"]["run.run_id"] == "run-20261128-0009"


# --- a scene brings the element it talks about into frame -------------------------------


def test_a_scene_with_a_focus_scrolls_that_element_into_view():
    out = drive(
        elements=['[data-card="injection_suspected"]'],
        steps=[
            [
                "applyScene",
                {
                    "scene_id": "D1",
                    "kind": "montage",
                    "page": "chatbot",
                    "view": {"focus": '[data-card="injection_suspected"]'},
                },
            ],
        ],
        settle_ms=1500,
    )
    assert [s["selector"] for s in out["scrolled"]] == ['[data-card="injection_suspected"]']
    assert out["scrolled"][0]["options"]["block"] == "center"


def test_a_focus_that_renders_late_is_found_when_it_appears_and_a_missing_one_is_dropped():
    out = drive(
        elements=["#never"],
        steps=[
            [
                "applyScene",
                {
                    "scene_id": "F2",
                    "kind": "replay",
                    "page": "safety",
                    "view": {"focus": "#absent"},
                },
            ]
        ],
        settle_ms=300,
    )
    assert out["scrolled"] == []


# --- the step drawer opens the scene's own run at the injection tag ---------------------


def test_the_drawer_for_an_injection_scene_opens_the_pinned_run_at_its_injection_tag():
    own = "run-20261128-0003"
    cards = [
        {"key": "c:c-0001", "kind": "call", "call_kind": "model", "call_id": "c-0001", "seq": 4},
        {"key": "s11", "kind": "control", "control": "injection_suspected", "seq": 11},
    ]
    out = drive(
        api={
            f"/api/portal/runs/{own}": run_view(own, cards=cards),
            "/api/portal/runs/current": run_view("run-20261128-0009", cards=[]),
            f"/api/portal/runs/{own}/trace": {
                "records": [
                    {"seq": 11, "control": "injection_suspected"},
                    {"seq": 4, "call_id": "c-0001"},
                ]
            },
        },
        steps=[
            [
                "applyScene",
                {
                    "scene_id": "D1",
                    "kind": "montage",
                    "page": "chatbot",
                    "view": {"run_id": own, "open_step": "injection"},
                },
            ],
        ],
        settle_ms=2500,
        pick=["drawer.open", "drawer.data.control", "drawer.records", "run.run_id"],
    )
    assert out["state"]["run.run_id"] == own
    assert out["state"]["drawer.open"] is True
    assert out["state"]["drawer.data.control"] == "injection_suspected"
    assert out["state"]["drawer.records"] == [{"seq": 11, "control": "injection_suspected"}]
    assert f"/api/portal/runs/{own}/trace" in out["calls"]
    assert "/api/portal/runs/run-20261128-0009/trace" not in out["calls"]


# --- small display faults -----------------------------------------------------------------


def test_the_switches_line_says_none_when_nothing_is_paused_or_off():
    out = drive(
        state={"safety": {"switches": {"paused_features": [], "tools_off": []}}},
        steps=[],
        pick=["switchesText()"],
    )
    assert out["state"]["switchesText()"] == "Switches: paused none · tools off none"


def test_the_switches_line_names_what_is_paused_and_what_is_off():
    out = drive(
        state={
            "safety": {
                "switches": {
                    "paused_features": ["leave"],
                    "tools_off": ["read_attendance", "send_message"],
                }
            }
        },
        steps=[],
        pick=["switchesText()"],
    )
    assert out["state"]["switchesText()"] == (
        "Switches: paused leave · tools off read_attendance, send_message"
    )


def test_an_element_that_is_drawn_but_hidden_is_scrolled_to_once_it_shows():
    out = drive(
        elements=[{"selector": "#trace-viewer", "visible_after_ms": 700}],
        steps=[
            [
                "applyScene",
                {
                    "scene_id": "F1",
                    "kind": "trace",
                    "page": "safety",
                    "view": {"focus": "#trace-viewer"},
                },
            ],
        ],
        settle_ms=2500,
    )
    assert [s["selector"] for s in out["scrolled"]] == ["#trace-viewer"]
    assert out["scrolled"][0]["visible"] is True
