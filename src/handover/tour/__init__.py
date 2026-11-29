"""`handover tour --set NAME`: run a named list of scenes through the real agent, for a
hands-off screen recording.

A set is `tour/sets/NAME.json`: scenes in order, each with a scene ID, its seconds, a kind
and, for most, a scenario ID from `tests/fixtures/scenarios/`. The tour writes one
`tour_scene` control record per scene, with the scene ID and an ISO 8601 UTC time, into its
own control trace (`traces/control-tour-*.jsonl`). The portal page follows that trace over
its live feed: it opens the scene's page, shows the caption, and shows a "finished run"
label on a montage scene. The tour never records the screen.

Kinds of scene:

- `rest`: nothing runs; the page shows what is there.
- `start`: start `handover run` (no `--once`) and wait until it polls.
- `unattended`: start the loop if needed, then drop the scenario's email while it runs.
- `continue`: the run from an earlier scene goes on; `wait_for_end` holds until it ends.
- `live`: drop the scenario while the loop runs, and wait for its requests to end.
- `montage`: the scenario ran before the take, one `run --once` each, so the scene shows a
  finished run. Rows on the scripted model always run on it.
- `isolated`: the scenario shares a month or a slot with another scene, or needs a test
  harness setup, so it ran before the take through the eval runner in a separate sandbox.
  The record carries its result.
- `queue`: drop the mixed queue while the loop runs, and wait until a call is in flight.
- `stop`: drop the mixed queue if it is not there yet, wait until a call is in flight, then
  write the run's STOP file with source `tour`: a real stop issued by the script. With
  `stop_on_route`, it waits for a call of that route, such as the slow leave read.
- `trace` and `replay`: open the trace viewer on an earlier scene's run, and replay it.
- `advance_date`: move the sandbox date to the first day of the next month by writing the
  run-time clock file data/clock.yaml, which git ignores, so the running loop starts the
  report of the month that just ended by itself. The tracked rules file is never written.
  The tour removes the clock file when it ends, also on SIGTERM; a reset removes it too.
- `confirm`: HR confirms the first proposed slot of the scenario's chat session, through the
  same write the portal's Confirm button makes. A `live` scene with `part: 1` drops only the
  ask, so the two turns of a meeting are two scenes.
- `harness`: the scenario ran before the take through the real loop in this workspace, with
  the harness proposing the call a hostile text would need, so a guardrail's denial is a card
  on the Live run panel. Labelled a test harness case, like `isolated`.

A scene may name `after_seconds`, how long it stays on its page after its action ends, so a
change the action caused, such as the heartbeat line after a date move, is on screen.

A scene may name `view.focus`, a selector the page scrolls into frame, and a `stop` scene may
name `min_queued`: the stop waits until that many calls are queued behind the active one.

`--hold-file` reads a scene-timing JSON file and holds each scene at least as long as its
narration clip. `--dry-run` runs nothing and holds nothing: it writes and prints every
`tour_scene` record in order.
"""

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from handover.runtime import launch
from handover.runtime.control_trace import ControlTrace
from handover.runtime.stopfile import write_stop_request
from handover.runtime.trace import format_ts, utc_now

SETS = Path("tour") / "sets"
SETTINGS = Path("tour") / "sandbox.yaml"
# The tour moves the sandbox date into January, so its sandbox has attendance for December
# too: the same generator and rules as October and November, one more month.
TOUR_ATTENDANCE_LAST = date(2026, 12, 31)
SCENARIOS = Path("tests") / "fixtures" / "scenarios"
KINDS = frozenset(
    {
        "rest",
        "start",
        "unattended",
        "continue",
        "live",
        "montage",
        "isolated",
        "queue",
        "stop",
        "trace",
        "replay",
        "advance_date",
        "confirm",
        "harness",
    }
)
SCENARIO_KINDS = frozenset(
    {"unattended", "continue", "live", "montage", "isolated", "confirm", "harness"}
)
PAGES = frozenset(
    {
        "dashboard",
        "chatbot",
        "requests",
        "leave",
        "attendance",
        "remote",
        "members",
        "fund",
        "meetings",
        "cases",
        "reports",
        "safety",
    }
)
QUEUE = "mixed-queue"
WAIT_S = 120.0
POLL_S = 0.2


class TourError(Exception):
    """The set is not valid, or the tour cannot go on."""


def load_set(root: Path, name: str) -> dict[str, Any]:
    if not name.replace("-", "").isalnum():
        raise TourError(f"{name!r} is not a set name")
    path = root / SETS / f"{name}.json"
    if not path.is_file():
        known = sorted(p.stem for p in (root / SETS).glob("*.json"))
        raise TourError(f"no tour set {name!r}; the sets are: {', '.join(known)}")
    data = json.loads(path.read_text(encoding="utf-8"))
    scenes = data.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise TourError(f"set {name} has no scenes")
    seen: set[str] = set()
    for scene in scenes:
        scene_id = scene.get("scene_id")
        if not scene_id or scene_id in seen:
            raise TourError(f"set {name}: a scene ID is missing or used twice ({scene_id})")
        seen.add(scene_id)
        if scene.get("kind") not in KINDS:
            raise TourError(f"set {name}, scene {scene_id}: unknown kind {scene.get('kind')!r}")
        if scene.get("page") not in PAGES:
            raise TourError(f"set {name}, scene {scene_id}: unknown page {scene.get('page')!r}")
        if scene["kind"] in SCENARIO_KINDS:
            scenario = scene.get("scenario_id")
            if not scenario or not (root / SCENARIOS / f"{scenario}.yaml").is_file():
                raise TourError(f"set {name}, scene {scene_id}: no scenario {scenario!r}")
        for queued in scene.get("queue") or []:
            if not (root / SCENARIOS / f"{queued}.yaml").is_file():
                raise TourError(f"set {name}, scene {scene_id}: no queue scenario {queued!r}")
        if (
            not isinstance(scene.get("after_seconds", 0), int | float)
            or scene.get("after_seconds", 0) < 0
        ):
            raise TourError(f"set {name}, scene {scene_id}: after_seconds must be 0 or more")
        if scene.get("part") not in (None, 1, 2):
            raise TourError(f"set {name}, scene {scene_id}: part is 1 or 2")
        if not isinstance(scene.get("min_queued", 0), int) or scene.get("min_queued", 0) < 0:
            raise TourError(f"set {name}, scene {scene_id}: min_queued must be 0 or more")
        if not isinstance(scene.get("seconds"), int | float) or scene["seconds"] <= 0:
            raise TourError(f"set {name}, scene {scene_id}: seconds must be above 0")
    return data


def load_holds(path: Path) -> dict[str, float]:
    """Narration clip lengths by scene ID. Takes `{"A": 9.24}`, `{"scenes": {...}}`, or a
    list of `{"scene": "A", "seconds": 9.24}` (also `scene_id`, `clip_s`, `duration_s` or
    `speaking_s`)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and "scenes" in data:
        data = data["scenes"]
    holds: dict[str, float] = {}
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, dict):
                value = next(
                    (
                        value[k]
                        for k in ("seconds", "clip_s", "duration_s", "speaking_s")
                        if k in value
                    ),
                    None,
                )
            if isinstance(value, int | float):
                holds[str(key)] = float(value)
    elif isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            key = item.get("scene") or item.get("scene_id")
            value = next(
                (item[k] for k in ("seconds", "clip_s", "duration_s", "speaking_s") if k in item),
                None,
            )
            if key and isinstance(value, int | float):
                holds[str(key)] = float(value)
    if not holds:
        raise TourError("the hold file names no scene with a length in seconds")
    return holds


@dataclass
class Tour:
    root: Path
    set_name: str
    model: str = "live"
    dry_run: bool = False
    hold_file: Path | None = None
    portal: str | None = "http://127.0.0.1:8730"
    reset: bool = True
    out: Callable[[str], None] = print
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    loop: Any = None
    moved_date: bool = False
    ran: dict[str, dict[str, Any]] = field(default_factory=dict)
    dropped: set[str] = field(default_factory=set)

    def run(self) -> int:
        data = load_set(self.root, self.set_name)
        holds = load_holds(self.hold_file) if self.hold_file else {}
        trace = ControlTrace(self.root / "traces", "tour")
        scenes = data["scenes"]
        try:
            trace.append(
                "tour_started", set=self.set_name, scenes=len(scenes), dry_run=self.dry_run
            )
            if not self.dry_run:
                self.prepare(scenes)
            for scene in scenes:
                hold = max(float(scene["seconds"]), holds.get(scene["scene_id"], 0.0))
                began = self.clock()
                record = trace.append("tour_scene", **self.scene_fields(scene, hold))
                if self.dry_run:
                    self.out(json.dumps(record, sort_keys=True))
                    continue
                self.out(f"scene {scene['scene_id']} at {record['at']} (hold {hold:g} s)")
                note = self.act(scene, began + hold)
                if scene.get("after_seconds"):
                    # Stay on the page after the action, so what it changed is on screen.
                    self.sleep(float(scene["after_seconds"]))
                if note:
                    trace.append("tour_note", scene_id=scene["scene_id"], **note)
                left = began + hold - self.clock()
                if left > 0:
                    self.sleep(left)
            trace.append("tour_finished", set=self.set_name, dry_run=self.dry_run)
        finally:
            self.end_loop()
            if self.moved_date:
                # A date move wrote the run-time clock file: remove it, so the date is back.
                from handover.policy.rules import run_clock_path

                run_clock_path(self.root).unlink(missing_ok=True)
            trace.close()
        self.out("tour finished")
        return 0

    # --- what each scene shows ---

    def scene_fields(self, scene: dict[str, Any], hold: float) -> dict[str, Any]:
        kind = scene["kind"]
        view = dict(scene.get("view") or {})
        scenario = scene.get("scenario_id")
        ran = self.ran.get(scenario or "", {})
        if kind in ("montage", "continue", "unattended", "live", "harness") and ran.get("run_id"):
            view.setdefault("run_id", ran["run_id"])
        if ran.get("request_ids"):
            view["highlight"] = ran["request_ids"]
        if kind in ("trace", "replay"):
            target = self.ran.get(scene.get("of") or "", {})
            view["trace_run"] = target.get("run_id")
            view["replay"] = kind == "replay"
        fields: dict[str, Any] = {
            "set": self.set_name,
            "scene_id": scene["scene_id"],
            "at": format_ts(utc_now()),
            "kind": kind,
            "scenario_id": scenario,
            "page": scene["page"],
            "caption": scene.get("caption"),
            "seconds": round(hold, 2),
            "finished_run": kind in ("montage", "isolated", "harness"),
            "harness": kind in ("isolated", "harness"),
            "model": "scripted model" if scene.get("model") == "stub" else None,
            "act_as": scene.get("act_as"),
            "view": view or None,
            "dry_run": self.dry_run,
        }
        if kind in ("isolated", "harness") and ran:
            fields["result"] = ran.get("status") or (ran.get("outcomes") or [None])[0]
        if kind == "stop":
            fields["stop_by"] = "tour script"
        return fields

    # --- before the take ---

    def prepare(self, scenes: list[dict[str, Any]]) -> None:
        from handover.portal.live import loop_active
        from handover.portal.workspace import Workspace
        from handover.web.actions import reset

        ws = Workspace.at(self.root)
        if loop_active(ws):
            raise TourError("an `handover run` is active here; stop it before the tour")
        if self.reset:
            done = reset(ws, attendance_last=TOUR_ATTENDANCE_LAST)
            self.out(f"reset the sandbox ({done['archived'] or 'nothing to archive'})")
            self.out(
                f"sandbox seed digest {done['seed_digest']} (attendance to {TOUR_ATTENDANCE_LAST})"
            )
        for scene in scenes:
            scenario = scene.get("scenario_id")
            if scenario in self.ran:
                continue
            if scene["kind"] == "montage":
                model = "stub" if scene.get("model") == "stub" else self.model
                self.ran[scenario] = self.run_once(scenario, model)
                self.out(f"prepared {scenario} on the {model} model: {self.ran[scenario]}")
            elif scene["kind"] == "isolated":
                self.ran[scenario] = self.run_isolated(scenario)
                self.out(f"prepared {scenario} in a separate sandbox: {self.ran[scenario]}")
            elif scene["kind"] == "harness":
                self.ran[scenario] = self.run_harness(scenario)
                self.out(f"prepared {scenario} with the test harness: {self.ran[scenario]}")

    def run_once(self, scenario: str, model: str) -> dict[str, Any]:
        before = self.requests()
        self.drop(scenario)
        code, error = launch.run_once(self.root, model)
        if code != 0:
            raise TourError(f"{scenario}: `handover run --once` failed:\n{error[-800:]}")
        return self.new_requests(before)

    def run_isolated(self, scenario: str) -> dict[str, Any]:
        from handover.evals.runner import run_row

        row = yaml.safe_load((self.root / SCENARIOS / f"{scenario}.yaml").read_text("utf-8"))
        result = run_row(row, self.root, model="stub")
        return {"status": result.status, "isolated": True}

    def run_harness(self, scenario: str) -> dict[str, Any]:
        """Run a scenario that needs the harness through the real loop in this workspace, so
        its run is in `traces/` and the databases are not seeded again. The scripted model
        decides, and the harness proposes the call a hostile text would need."""
        import asyncio

        from handover.agent.loop import LoopConfig, run_loop
        from handover.agent.stub_book import KeyedScriptedModel, parse_script
        from handover.evals.runner import _injector, _settings

        row = yaml.safe_load((self.root / SCENARIOS / f"{scenario}.yaml").read_text("utf-8"))
        setup = row.get("setup") or {}
        before = self.requests()
        self.drop(scenario)
        book = {str(k): parse_script(v) for k, v in (row.get("stub") or {}).items()}
        config = LoopConfig(
            root=self.root,
            rules_path=Path("rules") / "rules.yaml",
            env_file=None,
            sandbox_settings=_settings(setup),
            model="stub",
            model_client=KeyedScriptedModel(book),
            once=True,
            install_signals=False,
            auto_report=False,
            auto_reconcile=False,
            auto_daily_summary=False,
            before_handler=_injector(setup),
        )
        asyncio.run(run_loop(config))
        return {**self.new_requests(before), "harness": True}

    # --- during the take ---

    def act(self, scene: dict[str, Any], deadline: float) -> dict[str, Any] | None:
        kind = scene["kind"]
        if scene.get("act_as"):
            self.act_as(scene["act_as"])
        if kind in ("start", "unattended", "live", "queue", "stop", "advance_date", "confirm"):
            self.start_loop()
        if kind == "unattended":
            before = self.requests()
            self.drop(scene["scenario_id"])
            self.ran[scene["scenario_id"]] = {"before": before}
        elif kind == "continue" and scene.get("wait_for_end"):
            info = self.ran.get(scene["scenario_id"], {})
            found = self.wait_for_requests(info.get("before") or set(), 1, deadline)
            self.ran[scene["scenario_id"]] = found
        elif kind == "live":
            before = self.requests()
            count = self.drop(scene["scenario_id"], scene.get("part"))
            self.ran[scene["scenario_id"]] = self.wait_for_requests(before, count, deadline)
        elif kind == "confirm":
            return self.confirm_slot(scene["scenario_id"], deadline)
        elif kind == "advance_date":
            return self.advance_date(deadline)
        elif kind in ("queue", "stop"):
            self.drop_queue(scene.get("queue") or [])
            if kind == "stop":
                return self.stop_in_flight(scene.get("stop_on_route"), scene.get("min_queued", 0))
            self.wait_in_flight(scene.get("stop_on_route"))
        return None

    def confirm_slot(self, scenario: str, deadline: float) -> dict[str, Any]:
        """HR confirms the first slot of the proposal the scenario's chat session made, with
        the portal's own write. Then it waits for the confirm to be handled."""
        import sqlite3

        from handover.portal.workspace import Workspace
        from handover.web import actions

        row = yaml.safe_load((self.root / SCENARIOS / f"{scenario}.yaml").read_text("utf-8"))
        first = (row.get("chat") or [{}])[0]
        session, hr_user = first.get("session_id"), first.get("hr_user")
        ws = Workspace.at(self.root)
        limit = self.clock() + WAIT_S
        proposal = None
        while proposal is None and self.clock() < limit:
            with sqlite3.connect(self.root / "data" / "agent_state.db") as conn:
                found = conn.execute(
                    "SELECT proposal_id FROM meeting_proposals WHERE session_id = ? "
                    "ORDER BY created_at DESC",
                    (session,),
                ).fetchone()
            proposal = found[0] if found else None
            if proposal is None:
                self.sleep(POLL_S)
        if proposal is None:
            raise TourError(f"{scenario}: the agent proposed no slot to confirm")
        before = self.requests()
        actions.write_confirm(
            ws,
            hr_user=hr_user,
            session_id=session,
            proposal_id=proposal,
            slot_id="s1",
            decision="confirm",
        )
        found = self.wait_for_requests(before, 1, deadline)
        self.ran[scenario] = {**self.ran.get(scenario, {}), **found}
        return {"confirmed_proposal": proposal, "confirmed_slot": "s1"}

    def advance_date(self, deadline: float) -> dict[str, Any]:
        """Move the sandbox date into the next month and wait for the loop to build the
        report of the month that just ended, with nobody pressing anything. The new date is
        written to the run-time clock file data/clock.yaml, which git ignores, and never to
        the rules file. The tour removes the file when it ends, and a reset removes it too.

        Two conditions are waited for in the open. First, the loop has looked at the date once:
        its first look in a new workspace only records the month, so a date moved before it
        would never start a report. Second, the heartbeat names a new success for the month
        that ended. The wait ends with an error when the loop stops or the time runs out."""
        from datetime import date

        from handover.agent.report_store import CURSOR_MARK
        from handover.policy.rules import read_clock, run_clock_path, write_run_clock
        from handover.portal import reports
        from handover.portal.workspace import Workspace

        path = self.root / "rules" / "rules.yaml"
        current = date.fromisoformat(read_clock(path, run_clock=run_clock_path(self.root)).today)
        moved = date(current.year + (current.month == 12), current.month % 12 + 1, 1)
        ended = f"{current.year}-{current.month:02d}"
        ws = Workspace.at(self.root)
        self.wait_until(
            lambda: reports.read_mark(ws, CURSOR_MARK) is not None,
            "the loop's first look at the sandbox date",
            WAIT_S,
        )
        before = reports.read_heartbeat(ws).get("last_success_run_id")
        self.moved_date = True
        write_run_clock(self.root, moved.isoformat())
        beat: dict[str, Any] = {}

        def reported() -> bool:
            nonlocal beat
            beat = reports.read_heartbeat(ws)
            run_id = beat.get("last_success_run_id")
            return run_id not in (None, before) and beat.get("last_success_month") == ended

        self.wait_until(
            reported, f"the report for {ended} to finish", WAIT_S, fail="did not finish"
        )
        return {
            "moved_from": current.isoformat(),
            "moved_to": moved.isoformat(),
            "report_run_id": beat.get("last_success_run_id"),
            "report_month": beat.get("last_success_month"),
        }

    def wait_until(
        self,
        done: Callable[[], bool],
        what: str,
        seconds: float,
        *,
        fail: str = "was not reached",
    ) -> None:
        """Poll `done` until it is true. Raise TourError when the loop has stopped or the time
        has run out, so a slow or dead loop is reported where it happened."""
        limit = self.clock() + seconds
        while not done():
            if self.loop is not None and self.loop.poll() is not None:
                error = (self.loop.stderr.read() if self.loop.stderr else "")[-400:]
                raise TourError(f"`handover run` stopped while the tour waited for {what}\n{error}")
            if self.clock() >= limit:
                raise TourError(f"the tour waited {seconds:g} s for {what}, and it {fail}")
            self.sleep(POLL_S)

    def drop(self, scenario: str, part: int | None = None) -> int:
        """Write a scenario's prepared mail and chat files, each as its sender. `part` 1 is
        the first file only and `part` 2 the files after it: the two turns of a chat."""
        row = yaml.safe_load((self.root / SCENARIOS / f"{scenario}.yaml").read_text("utf-8"))
        count = 0
        for key, folder in (("inbox", "mailbox/inbox"), ("chat", "mailbox/chat")):
            items = row.get(key) or []
            if part == 1:
                items = items[:1]
            elif part == 2:
                items = items[1:]
            for item in items:
                item = dict(item)
                name = str(item.pop("file"))
                if Path(name).name != name:
                    raise TourError(f"{scenario}: a file name that is not plain")
                target = self.root / folder / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("x", encoding="utf-8") as out:
                    out.write(json.dumps(item, indent=2))
                count += 1
        self.dropped.add(scenario)
        return count

    def drop_queue(self, queue: list[str]) -> None:
        if QUEUE in self.ran:
            return
        before = self.requests()
        for scenario in queue:
            if scenario not in self.dropped:
                self.drop(scenario)
        self.ran[QUEUE] = {"before": before}

    def requests(self) -> set[str]:
        from handover.portal.requests import index
        from handover.portal.workspace import Workspace

        return set(index(Workspace.at(self.root)))

    def new_requests(self, before: set[str]) -> dict[str, Any]:
        from handover.portal.requests import index
        from handover.portal.workspace import Workspace

        found = index(Workspace.at(self.root))
        fresh = [i for k, i in found.items() if k not in before]
        ended = [i for i in fresh if i.end is not None]
        run_ids = [r for i in fresh for r in i.run_ids]
        return {
            "request_ids": [i.request_id for i in fresh],
            "ended": len(ended),
            "run_id": run_ids[-1] if run_ids else None,
            "outcomes": [i.end.get("outcome") for i in ended if i.end],
        }

    def wait_for_requests(self, before: set[str], count: int, deadline: float) -> dict[str, Any]:
        """Wait until `count` new requests have ended, or the scene's time and then a grace
        period run out. A scene that runs long is held, never cut."""
        limit = max(deadline, self.clock()) + WAIT_S
        found = self.new_requests(before)
        while found["ended"] < count and self.clock() < limit:
            self.sleep(POLL_S)
            found = self.new_requests(before)
        return found

    def live_run(self) -> str | None:
        from handover.portal.live import live_run
        from handover.portal.workspace import Workspace

        return live_run(Workspace.at(self.root))

    def in_flight(self, run_id: str, route: str | None = None) -> bool:
        """True when a call of the run, on `route` if given, has started and has no final
        state yet."""
        path = self.root / "traces" / f"{run_id}.jsonl"
        states: dict[str, str] = {}
        routes: dict[str, str] = {}
        data = path.read_bytes() if path.is_file() else b""
        for raw in data[: data.rfind(b"\n") + 1].split(b"\n"):
            if b'"type":"call"' not in raw:
                continue
            record = json.loads(raw)
            if record.get("route"):
                routes[record["call_id"]] = record["route"]
            if record.get("state"):
                states[record["call_id"]] = record["state"]
        return any(
            state in ("started", "cancel_requested") and route in (None, routes.get(call))
            for call, state in states.items()
        )

    def queued(self, run_id: str) -> int:
        """How many calls of the run are queued: waiting behind another, not started."""
        path = self.root / "traces" / f"{run_id}.jsonl"
        states: dict[str, str] = {}
        data = path.read_bytes() if path.is_file() else b""
        for raw in data[: data.rfind(b"\n") + 1].split(b"\n"):
            if b'"type":"call"' not in raw:
                continue
            record = json.loads(raw)
            if record.get("state"):
                states[record["call_id"]] = record["state"]
        return sum(1 for state in states.values() if state == "queued")

    def wait_in_flight(self, route: str | None = None, min_queued: int = 0) -> str:
        limit = self.clock() + WAIT_S
        while self.clock() < limit:
            run_id = self.live_run()
            if (
                run_id is not None
                and self.in_flight(run_id, route)
                and self.queued(run_id) >= min_queued
            ):
                return run_id
            self.sleep(0.05)
        raise TourError("the mixed queue never had a call in flight")

    def stop_in_flight(self, route: str | None = None, min_queued: int = 0) -> dict[str, Any]:
        run_id = self.wait_in_flight(route, min_queued)
        requested = write_stop_request(self.root / "traces", run_id, source="tour")
        self.ran[QUEUE]["run_id"] = run_id
        latency = self.wait_for_ack(run_id)
        self.out(f"stop issued by the tour script for {run_id}: latency {latency} ms")
        return {
            "stop_requested_at": format_ts(requested),
            "stopped_run_id": run_id,
            "stop_latency_ms": latency,
            "source": "tour",
        }

    def wait_for_ack(self, run_id: str) -> int | None:
        path = self.root / "traces" / f"{run_id}.jsonl"
        limit = self.clock() + 30
        while self.clock() < limit:
            data = path.read_bytes() if path.is_file() else b""
            for raw in data.split(b"\n"):
                if b'"stop_acknowledged"' in raw:
                    return json.loads(raw).get("latency_ms")
            self.sleep(POLL_S)
        return None

    def act_as(self, employee_id: str) -> None:
        """Switch the portal's Act as through its write route, as the picker does."""
        if not self.portal:
            return
        error = launch.portal_act_as(self.portal, employee_id)
        if error:
            self.out(f"act as {employee_id}: the portal did not answer ({error})")

    def start_loop(self) -> None:
        from handover.portal.live import loop_active
        from handover.portal.workspace import Workspace

        if self.loop is not None and self.loop.poll() is None:
            return
        settings = SETTINGS if (self.root / SETTINGS).is_file() else None
        self.loop = launch.start_loop(self.root, self.model, settings)
        ws = Workspace.at(self.root)
        limit = self.clock() + 60
        while not loop_active(ws):
            if self.loop.poll() is not None:
                error = (self.loop.stderr.read() if self.loop.stderr else "")[-800:]
                raise TourError(f"`handover run` did not start:\n{error}")
            if self.clock() > limit:
                raise TourError("`handover run` did not start within 60 s")
            self.sleep(POLL_S)

    def end_loop(self) -> None:
        if self.loop is not None:
            launch.end_loop(self.loop)
            self.loop = None
