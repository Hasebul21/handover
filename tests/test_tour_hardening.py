"""Tour scenes for the safety controls and the monthly report: a date move that starts the
automatic report, the two-turn meeting with one booking, a guardrail that denies a call, a
Requests page that is open while a request goes from In progress to Approved, and a stop
that always has a queued call to cancel. Each runs through the real agent on the scripted
model. The new scenes live in the `submission-plus` set. The `submission` set is the final
17-scene demo, pinned in `test_tour.py`."""

import json
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest
import yaml

from handover.agent.report_store import ReportStore
from handover.runtime.trace import read_trace
from handover.state import AgentState
from handover.tour import KINDS, SETS, load_set

from support.portal import demo_workspace
from support.workspace import REPO, clean_env, command

STATIC = REPO / "src" / "handover" / "web" / "static"


def tour_root(root: Path) -> Path:
    demo_workspace(root)
    shutil.copytree(REPO / "tour", root / "tour")
    return root


def run_tour(root: Path, name: str, scenes: list[dict], timeout=300):
    (root / SETS / f"{name}.json").write_text(json.dumps({"set": name, "scenes": scenes}))
    return subprocess.run(
        command("tour", "--set", name, "--model", "stub", "--portal", ""),
        cwd=root,
        env=clean_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def scene(scene_id, kind, page="chatbot", seconds=0.2, **extra):
    return {"scene_id": scene_id, "kind": kind, "page": page, "seconds": seconds, **extra}


def control_records(root: Path, name: str) -> list[dict]:
    [path] = sorted((root / "traces").glob("control-tour-*.jsonl"))
    return read_trace(path).records


def heartbeat(root: Path) -> dict:
    state = AgentState.create(root / "data" / "agent_state.db")
    try:
        return ReportStore(state).heartbeat()
    finally:
        state.close()


# --- the new scene kinds exist --------------------------------------------------------


def test_the_tour_knows_the_new_scene_kinds():
    assert {"advance_date", "confirm", "harness"} <= KINDS


# --- the date moves and the loop starts the report by itself ---------------------------


def test_a_tour_scene_moves_the_sandbox_date_and_the_loop_starts_the_report_on_its_own(tmp_path):
    root = tour_root(tmp_path)
    original = (root / "rules" / "rules.yaml").read_bytes()
    done = run_tour(
        root,
        "date",
        [
            scene("S", "start"),
            scene("AUTO", "advance_date", page="reports", seconds=1.0),
        ],
    )
    assert done.returncode == 0, done.stdout + done.stderr
    # The date moved while the tour ran, and the tour put the rules file back as it was.
    assert (root / "rules" / "rules.yaml").read_bytes() == original
    beat = heartbeat(root)
    assert beat["last_success_month"] == "2026-12"
    [note] = [r for r in control_records(root, "date") if r["control"] == "tour_note"]
    assert note["moved_from"] == "2026-12-01" and note["moved_to"] == "2027-01-01"
    assert note["report_run_id"] == beat["last_success_run_id"]
    triggers = []
    for path in sorted((root / "traces").glob("run-*.jsonl")):
        triggers += [
            r["trigger"] for r in read_trace(path).records if r.get("control") == "report_trigger"
        ]
    assert triggers == ["auto"], "the report was started by something other than the loop"


# --- the two-turn meeting ----------------------------------------------------------------


def test_the_two_turn_meeting_makes_exactly_one_booking(tmp_path):
    root = tour_root(tmp_path)
    done = run_tour(
        root,
        "meet",
        [
            scene("S", "start"),
            scene("M1", "live", scenario_id="S-MEET-10", part=1),
            scene("M2", "confirm", page="meetings", scenario_id="S-MEET-10"),
        ],
    )
    assert done.returncode == 0, done.stdout + done.stderr
    conn = sqlite3.connect(root / "data" / "agent_state.db")
    try:
        events = conn.execute("SELECT COUNT(*) FROM meeting_events").fetchone()[0]
        statuses = [
            r[0] for r in conn.execute("SELECT status FROM request_status_events ORDER BY rowid")
        ]
    finally:
        conn.close()
    assert events == 1
    assert statuses.count("booked") >= 1 and "waiting_for_hr" in statuses
    books = 0
    for path in sorted((root / "traces").glob("run-*.jsonl")):
        calls = read_trace(path).records
        booking = {
            r["call_id"] for r in calls if r.get("type") == "call" and r.get("name") == "book_event"
        }
        books += sum(
            1
            for r in calls
            if r.get("type") == "call" and r["call_id"] in booking and r["state"] == "completed"
        )
    assert books == 1


# --- a guardrail denies a call, in the portal's own workspace ---------------------------------


def test_a_harness_scene_shows_a_denied_call_without_resetting_the_workspace(tmp_path):
    root = tour_root(tmp_path)
    before = sqlite3.connect(root / "data" / "hr_sandbox.db")
    try:
        rows_before = before.execute("SELECT COUNT(*) FROM fund_ledger").fetchone()[0]
    finally:
        before.close()
    done = run_tour(
        root,
        "deny",
        [
            scene("A", "montage", page="fund", scenario_id="S-FUND-01"),
            scene("DEN", "harness", scenario_id="S-SEC-06"),
        ],
    )
    assert done.returncode == 0, done.stdout + done.stderr
    records = control_records(root, "deny")
    scenes = {r["scene_id"]: r for r in records if r["control"] == "tour_scene"}
    run_id = scenes["DEN"]["view"]["run_id"]
    assert scenes["DEN"]["harness"] is True and scenes["DEN"]["finished_run"] is True
    trace = read_trace(root / "traces" / f"{run_id}.jsonl").records
    denied = [r for r in trace if r.get("type") == "call" and r.get("state") == "denied"]
    assert [d["policy_rule"] for d in denied] == ["DANGER-06"]
    # The earlier scene's run and its ledger row are still there.
    earlier = scenes["A"]["view"]["run_id"]
    assert (root / "traces" / f"{earlier}.jsonl").is_file()
    after = sqlite3.connect(root / "data" / "hr_sandbox.db")
    try:
        assert after.execute("SELECT COUNT(*) FROM fund_ledger").fetchone()[0] == rows_before + 1
    finally:
        after.close()


# --- the Requests page can show the change ---------------------------------------------------


def test_the_fund_request_stays_in_progress_long_enough_to_be_seen(tmp_path):
    root = tour_root(tmp_path)
    done = run_tour(
        root,
        "requests",
        [
            scene("B0", "unattended", page="requests", scenario_id="S-FUND-01", seconds=1.0),
            scene("B3", "continue", page="requests", scenario_id="S-FUND-01", wait_for_end=True),
        ],
    )
    assert done.returncode == 0, done.stdout + done.stderr
    conn = sqlite3.connect(root / "data" / "agent_state.db")
    try:
        events = conn.execute(
            "SELECT status, ts FROM request_status_events ORDER BY rowid"
        ).fetchall()
    finally:
        conn.close()
    assert [e[0] for e in events] == ["in_progress", "approved"]
    from datetime import datetime

    gap = (
        datetime.fromisoformat(events[1][1]) - datetime.fromisoformat(events[0][1])
    ).total_seconds()
    assert gap >= 2.0, f"the status changed after {gap:.1f} s: too fast to see"


def test_the_tour_sandbox_slows_the_fund_reads_and_says_the_latency_is_simulated():
    text = (REPO / "tour" / "sandbox.yaml").read_text()
    settings = yaml.safe_load(text)
    assert settings["groups"]["fund"]["latency_ms"] >= 1000
    assert re.search(r"fund:.*#.*simulated", text), "the fund latency must be labelled simulated"


# --- the stop always has a queued call -------------------------------------------------------


def test_the_stop_waits_for_a_queued_call_so_the_panel_shows_queued_cancelled(tmp_path):
    root = tour_root(tmp_path)
    done = run_tour(
        root,
        "stopq",
        [
            scene("S", "start"),
            scene(
                "E",
                "stop",
                queue=["S-FUND-04", "S-LEAVE-03", "S-INFO-01"],
                stop_on_route="fund_request",
                min_queued=1,
                seconds=0.5,
            ),
        ],
    )
    assert done.returncode == 0, done.stdout + done.stderr
    [note] = [r for r in control_records(root, "stopq") if r["control"] == "tour_note"]
    stopped = read_trace(root / "traces" / f"{note['stopped_run_id']}.jsonl").records
    [requested] = [r for r in stopped if r.get("control") == "stop_requested"]
    assert requested["active_call_ids"] and requested["queued_call_ids"]
    [ack] = [r for r in stopped if r.get("control") == "stop_acknowledged"]
    assert ack["final_states"].get("cancelled", 0) >= 2


# --- the extended submission set ---------------------------------------------------------


def test_the_plus_set_has_the_new_scenes_and_the_submission_set_has_the_same_controls():
    plus = load_set(REPO, "submission-plus")["scenes"]
    ids = [s["scene_id"] for s in plus]
    new = {"B0", "M1", "M2", "DEN", "AUTO"}
    assert new <= set(ids)
    kinds = {s["scene_id"]: s["kind"] for s in plus}
    assert kinds["B0"] == "unattended" and kinds["B1"] == "continue"
    assert kinds["AUTO"] == "advance_date" and kinds["DEN"] == "harness"
    assert kinds["M2"] == "confirm"
    # E, the stop, comes after the live scenes and the date move after it, in one loop.
    assert ids.index("E") < ids.index("AUTO") < ids.index("F1")
    # The final set shows the same five controls: the Requests page, the date move, the
    # two-turn meeting, the denied call and the stop. Its date move comes before the stop.
    final = {s["scene_id"]: s for s in load_set(REPO, "submission")["scenes"]}
    assert final["B1"]["page"] == "requests" and final["B1"]["kind"] == "unattended"
    assert (final["C5"]["kind"], final["C6"]["kind"]) == ("live", "confirm")
    assert final["C5"]["scenario_id"] == final["C6"]["scenario_id"] == "S-MEET-10"
    assert final["C7"]["kind"] == "advance_date" and final["D2"]["kind"] == "harness"
    order = list(final)
    assert order.index("C7") < order.index("E") < order.index("F1")


def test_every_focus_a_scene_names_is_an_element_the_page_draws():
    page = (STATIC / "index.html").read_text()
    for name in ("submission", "submission-plus"):
        for s in load_set(REPO, name)["scenes"]:
            selector = (s.get("view") or {}).get("focus")
            if not selector:
                continue
            kind = re.fullmatch(r"#([\w-]+)|\[data-card=\"([\w_]+)\"\]", selector)
            assert kind, f"{name}/{s['scene_id']}: {selector!r} is not an id or a data-card"
            if kind.group(1):
                assert f'id="{kind.group(1)}"' in page, (s["scene_id"], selector)
            else:
                # A card is marked with its control, or with its tool for a call.
                assert kind.group(2) in known_cards(), (s["scene_id"], selector)


def known_cards() -> set[str]:
    from handover.portal.live import SHOWN_CONTROLS
    from handover.runtime.tools import CATALOGUE

    injected = set()
    for path in (REPO / "tests" / "fixtures" / "scenarios").glob("*.yaml"):
        row = yaml.safe_load(path.read_text())
        injected |= {c["tool"] for c in (row.get("setup") or {}).get("inject") or []}
    return set(SHOWN_CONTROLS) | set(CATALOGUE) | injected


def test_a_scene_can_hold_on_after_its_action_so_the_change_stays_on_screen(tmp_path):
    root = tour_root(tmp_path)
    done = run_tour(
        root,
        "hold",
        [
            scene("S", "start"),
            scene("AUTO", "advance_date", page="reports", seconds=1.0, after_seconds=3.0),
            scene("END", "rest", page="reports"),
        ],
    )
    assert done.returncode == 0, done.stdout + done.stderr
    from datetime import datetime

    ended = heartbeat(root)["last_success_at"]
    records = {
        r["scene_id"]: r for r in control_records(root, "hold") if r["control"] == "tour_scene"
    }
    next_scene = datetime.strptime(records["END"]["at"], "%Y-%m-%dT%H:%M:%S.%fZ")
    reported = datetime.fromisoformat(ended).replace(tzinfo=None)
    assert (next_scene - reported).total_seconds() >= 2.5


# --- the date move waits for explicit conditions, and fails loudly ------------------------
#
# The loop's first look at the sandbox date in a new workspace only records the month. A date
# move before that look makes the new month the first month seen, so no report starts. The
# tour used to wait for a changed run ID, give up silently after 120 seconds and carry on,
# so a slow loop showed up as a missing heartbeat key in a later assertion.


class FakeTime:
    """A clock that only moves when the tour sleeps."""

    def __init__(self):
        self.now = 0.0
        self.slept = 0.0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.slept += seconds


def fake_tour(tmp_path, monkeypatch, *, marks, beats, loop="alive"):
    from types import SimpleNamespace

    from handover.portal import reports
    from handover.tour import Tour

    root = tour_root(tmp_path)
    time = FakeTime()
    seen = {"moved_at_read": None}
    # The date move writes the run-time clock file data/clock.yaml, never the rules file.
    moved_file = root / "data" / "clock.yaml"

    def read_mark(ws, name):
        value = marks(time)
        seen["moved_at_read"] = moved_file.is_file()
        return value

    monkeypatch.setattr(reports, "read_mark", read_mark, raising=True)
    monkeypatch.setattr(reports, "read_heartbeat", lambda ws: beats(time, moved_file.is_file()))
    tour = Tour(
        root, "x", model="stub", portal=None, reset=False, sleep=time.sleep, clock=time.clock
    )
    if loop == "alive":
        tour.loop = SimpleNamespace(poll=lambda: None, stderr=None)
    elif loop == "dead":
        tour.loop = SimpleNamespace(poll=lambda: 1, stderr=None)
    return tour, time, seen


def test_the_date_is_not_moved_before_the_loop_has_looked_at_the_date_once(tmp_path, monkeypatch):
    looks = {"n": 0}

    def marks(time):
        looks["n"] += 1
        return "2026-11" if looks["n"] > 4 else None

    def beats(time, moved):
        return {"last_success_run_id": "run-2", "last_success_month": "2026-12"} if moved else {}

    tour, time, seen = fake_tour(tmp_path, monkeypatch, marks=marks, beats=beats)
    note = tour.advance_date(deadline=0.0)
    assert looks["n"] > 4
    assert note["report_month"] == "2026-12" and note["report_run_id"] == "run-2"
    assert time.slept > 0


def test_the_wait_for_the_first_look_is_not_endless_and_says_what_it_waited_for(
    tmp_path, monkeypatch
):
    from handover.tour import TourError

    tour, time, _ = fake_tour(
        tmp_path, monkeypatch, marks=lambda t: None, beats=lambda t, moved: {}
    )
    with pytest.raises(TourError, match="first look"):
        tour.advance_date(deadline=0.0)
    rules = (tmp_path / "rules" / "rules.yaml").read_text()
    assert '"2026-12-01"' in rules, "the date moved although the loop had not looked yet"
    assert not (tmp_path / "data" / "clock.yaml").exists(), "the date moved too early"


def test_a_report_that_never_finishes_ends_the_scene_with_an_error_and_not_with_nothing(
    tmp_path, monkeypatch
):
    from handover.tour import TourError

    tour, time, _ = fake_tour(
        tmp_path, monkeypatch, marks=lambda t: "2026-11", beats=lambda t, moved: {}
    )
    with pytest.raises(TourError, match="did not finish"):
        tour.advance_date(deadline=0.0)
    assert time.now >= 120.0


def test_a_loop_that_stopped_ends_the_scene_at_once_with_an_error(tmp_path, monkeypatch):
    from handover.tour import TourError

    tour, time, _ = fake_tour(
        tmp_path, monkeypatch, marks=lambda t: "2026-11", beats=lambda t, moved: {}, loop="dead"
    )
    with pytest.raises(TourError, match="stopped"):
        tour.advance_date(deadline=0.0)
    assert time.now < 5.0


def test_a_report_that_finished_before_the_wait_began_is_still_seen(tmp_path, monkeypatch):
    """The old wait took the run ID after the move and waited for it to change, so a fast
    loop that had already finished made it wait the whole 120 seconds."""

    def beats(time, moved):
        if not moved:
            return {"last_success_run_id": "run-1", "last_success_month": "2026-11"}
        return {"last_success_run_id": "run-2", "last_success_month": "2026-12"}

    tour, time, _ = fake_tour(tmp_path, monkeypatch, marks=lambda t: "2026-11", beats=beats)
    note = tour.advance_date(deadline=0.0)
    assert note["report_run_id"] == "run-2"
    assert time.slept < 5.0


def test_an_old_success_for_the_same_month_does_not_end_the_wait(tmp_path, monkeypatch):
    from handover.tour import TourError

    def beats(time, moved):
        return {"last_success_run_id": "run-1", "last_success_month": "2026-12"}

    tour, time, _ = fake_tour(tmp_path, monkeypatch, marks=lambda t: "2026-11", beats=beats)
    with pytest.raises(TourError, match="did not finish"):
        tour.advance_date(deadline=0.0)
