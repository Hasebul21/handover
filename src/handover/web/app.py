"""The HR portal (contract decisions 30 and 31). `handover serve` runs it on loopback.

`/` is the one-page UI and `/static/` its files. Every route under /api/portal/ is GET
only and reads through the read model in `handover.portal`. `/api/live` is the live feed
for the page's EventSource: status events, the live run's records, the control records
and the header. The whole app has six write routes (`ALLOWED_WRITES`): chat, confirm,
stop, reset, `Try it` and "Act as". Each writes one file the agent already reads, or one
control record, and decides nothing (`handover.web.actions`).

The caller is the employee the server's "Act as" value names. It is set when the server
starts and changed only by `POST /api/act-as`, which takes an ID from the seeded list,
holds it on the server and writes an `act_as_changed` control record. No header, cookie or
query field of any other request can change it. Every response is masked once more on its
way out: no file path, no unmasked mobile number and no key.

A hostile web page in the same browser is kept out twice. A request whose Host is not the
loopback address is refused, so a name rebound to 127.0.0.1 gets nothing (DNS rebinding).
A write must carry the `X-Portal-Request` header, which a page on another origin cannot add
without a CORS preflight, and the app allows no CORS.
"""

import asyncio
import json
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any

import yaml
from fastapi import FastAPI, Query, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from handover.portal import (
    attendance,
    cases,
    chat,
    dashboard,
    events,
    fund,
    leave,
    live,
    meetings,
    members,
    outbox,
    reports,
    requests,
    safety,
)
from handover.portal.mask import scrub, scrub_text
from handover.portal.viewer import BadQuery, Forbidden, NotFound, Viewer, viewer_for
from handover.portal.workspace import Workspace
from handover.runtime.control_trace import ControlTrace, control_files
from handover.web import actions

STATIC = Path(__file__).parent / "static"
ALLOWED_WRITES = frozenset(
    {
        ("POST", "/api/chat"),
        ("POST", "/api/chat/confirm"),
        ("POST", "/api/stop"),
        ("POST", "/api/reset"),
        ("POST", "/api/demo/try/{scenario_id}"),
        # "Act as": the sandbox identity picker and the tour (scene D2) switch users here.
        ("POST", "/api/act-as"),
    }
)
# Decision 31: one happy and one unhappy scenario for each page's "Try it" control.
TRY_IT = frozenset(
    {
        "S-FUND-01",
        "S-FUND-09",
        "S-LEAVE-01",
        "S-LEAVE-02",
        "S-INFO-02",
        "S-INFO-03",
        "S-REPORT-01",
        "S-REPORT-04",
        "S-MEET-01",
        "S-MEET-02",
        "S-SEC-01",
        "S-ROUTE-02",
    }
)
LOOPBACK_HOSTS = ("127.0.0.1", "localhost")
WRITE_HEADER = "X-Portal-Request"
MAX_WAIT_S = 25.0
POLL_S = 0.2
DROP_FOLDERS = {"inbox": "inbox", "chat": "chat"}
LIVE_POLL_S = 0.25
LIVE_MAX_S = 55.0
# A new connection sends the control records of the last few seconds again: the browser
# reconnects a second after a stream ends, and a tour scene written in that gap must not be lost.
# The page skips a record it has already applied.
CONTROL_REPLAY_S = 5.0
SECURITY_HEADERS = {
    # Alpine.js evaluates its attribute expressions with Function(), so scripts need
    # 'unsafe-eval'; every script is a file from this server, and the page binds text only.
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-eval'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class Conflict(Exception):
    """The write would replace a file that is already there."""


class ActAs(BaseModel):
    employee_id: str = Field(pattern=r"^E\d{3}$")


class ChatIn(BaseModel):
    text: str | None = Field(default=None, max_length=actions.MAX_CHAT_CHARS)
    button: str | None = Field(default=None, max_length=40)
    month: str | None = Field(default=None, max_length=7)


class ConfirmIn(BaseModel):
    proposal_id: str = Field(max_length=20)
    slot_id: str = Field(max_length=4)
    decision: str = Field(default="confirm", max_length=10)


class ResetIn(BaseModel):
    confirm: str = Field(max_length=10)


def create_app(ws: Workspace, *, act_as: str) -> FastAPI:
    viewer_for(ws, act_as)  # refuse to start for an employee who is not on record
    app = FastAPI(title="Handover portal", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.act_as = act_as
    app.state.sessions = {}
    control = ControlTrace(ws.traces, "portal")
    app.state.control = control

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"  # a new version shows on reload
        return response

    @app.middleware("http")
    async def writes_carry_the_portal_header(request: Request, call_next: Any) -> Any:
        if request.method not in ("GET", "HEAD") and request.headers.get(WRITE_HEADER) != "1":
            return JSONResponse({"detail": f"a write needs the {WRITE_HEADER} header"}, 403)
        return await call_next(request)

    # Added last, so it runs first: a foreign Host is refused before anything else.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(LOOPBACK_HOSTS))

    hide = tuple(dict.fromkeys((str(ws.root.resolve()), str(ws.root.absolute()))))

    def viewer() -> Viewer:
        return viewer_for(ws, app.state.act_as)

    def send(data: Any, status_code: int = 200) -> JSONResponse:
        return JSONResponse(scrub(data, hide=hide), status_code=status_code)

    def session() -> str:
        who = app.state.act_as
        if who not in app.state.sessions:
            app.state.sessions[who] = actions.new_session(ws)
        return app.state.sessions[who]

    errors = (
        (Forbidden, 403),
        (NotFound, 404),
        (Conflict, 409),
        (actions.Busy, 409),
        (BadQuery, 422),
    )
    for error, code in errors:

        def handler(_: Request, exc: Exception, code: int = code) -> JSONResponse:
            return send({"detail": str(exc)}, status_code=code)

        app.add_exception_handler(error, handler)

    Employee = Annotated[str | None, Query(pattern=r"^E\d{3}$")]
    Month = Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}$")]

    @app.get("/api/portal/me")
    def me() -> JSONResponse:
        v = viewer()
        return send({"employee_id": v.employee_id, "is_hr": v.is_hr, "label": v.label})

    @app.get("/api/portal/dashboard")
    def dashboard_route() -> JSONResponse:
        return send(dashboard.dashboard_page(ws, viewer()))

    @app.get("/api/portal/requests")
    def requests_route(
        employee: Employee = None,
        type: Annotated[str | None, Query()] = None,
        status: Annotated[str | None, Query()] = None,
    ) -> JSONResponse:
        found = requests.list_requests(ws, viewer(), employee=employee, type=type, status=status)
        return send({"requests": found})

    @app.get("/api/portal/requests/{request_id}")
    def request_route(request_id: str) -> JSONResponse:
        return send(requests.get_request(ws, viewer(), request_id))

    @app.get("/api/portal/requests/{request_id}/trace")
    def trace_route(request_id: str) -> JSONResponse:
        return send(requests.request_trace(ws, viewer(), request_id))

    @app.get("/api/portal/fund")
    def fund_route(employee: Employee = None) -> JSONResponse:
        return send(fund.fund_page(ws, viewer(), employee))

    @app.get("/api/portal/leave")
    def leave_route(employee: Employee = None, month: Month = None) -> JSONResponse:
        return send(leave.leave_page(ws, viewer(), employee, month))

    @app.get("/api/portal/attendance")
    def attendance_route(employee: Employee = None, month: Month = None) -> JSONResponse:
        return send(attendance.attendance_page(ws, viewer(), employee, month))

    @app.get("/api/portal/remote-work")
    def remote_route(employee: Employee = None, month: Month = None) -> JSONResponse:
        return send(attendance.remote_work_page(ws, viewer(), employee, month))

    @app.get("/api/portal/members")
    def members_route(
        q: Annotated[str | None, Query(max_length=80)] = None,
        team: Annotated[str | None, Query(max_length=40)] = None,
    ) -> JSONResponse:
        return send(members.directory(ws, viewer(), q, team))

    @app.get("/api/portal/members/{employee_id}")
    def member_route(employee_id: str) -> JSONResponse:
        return send(members.profile(ws, viewer(), employee_id))

    @app.get("/api/portal/meetings")
    def meetings_route(week: Annotated[str | None, Query(max_length=10)] = None) -> JSONResponse:
        return send(meetings.meetings_page(ws, viewer(), week))

    @app.get("/api/portal/cases")
    def cases_route() -> JSONResponse:
        return send(cases.cases_page(ws, viewer()))

    @app.get("/api/portal/reports")
    def reports_route() -> JSONResponse:
        return send(reports.reports_list(ws, viewer()))

    @app.get("/api/portal/reports/progress")
    def progress_route() -> JSONResponse:
        return send(reports.report_progress(ws, viewer()))

    @app.get("/api/portal/reports/heartbeat")
    def report_heartbeat_route() -> JSONResponse:
        return send(reports.report_heartbeat(ws, viewer()))

    @app.get("/api/portal/reports/{month}")
    def report_route(month: str) -> JSONResponse:
        return send(reports.open_report(ws, viewer(), month))

    @app.get("/api/portal/reports/{month}/download/{fmt}")
    def download_route(month: str, fmt: str) -> PlainTextResponse:
        file = reports.report_download(ws, viewer(), month, fmt)
        text = file["text"]
        for folder in hide:
            text = text.replace(folder, "[path hidden]")
        return PlainTextResponse(
            scrub_text(text),
            media_type=file["media_type"],
            headers={"Content-Disposition": f'attachment; filename="{file["filename"]}"'},
        )

    @app.get("/api/portal/safety")
    def safety_route() -> JSONResponse:
        return send(safety.safety_page(ws, viewer()))

    @app.get("/api/portal/chat")
    def chat_route() -> JSONResponse:
        return send(chat.chat_page(ws, viewer()))

    @app.get("/api/portal/events")
    async def events_route(
        after: Annotated[int, Query(ge=0)] = 0,
        wait: Annotated[float, Query(ge=0, le=MAX_WAIT_S)] = 0,
    ) -> JSONResponse:
        """Status events after an event number. With `wait`, hold the poll open until an
        event arrives or the wait ends."""
        who = viewer()
        deadline = time.monotonic() + wait
        while True:
            page = events.events_since(ws, who, after)
            if page["events"] or time.monotonic() >= deadline:
                return send(page)
            await asyncio.sleep(min(POLL_S, max(deadline - time.monotonic(), 0)))

    @app.get("/api/portal/rules")
    def rules_route() -> JSONResponse:
        """Each rule ID with its reason and its setting in the rules file, for the drawer."""
        data = ws.rules().data
        return send(
            {
                "rules": {
                    rule_id: {"text": meta.reason, "setting": data.rule_index.get(rule_id)}
                    for rule_id, meta in sorted(data.rule_meta.items())
                }
            }
        )

    @app.get("/api/portal/try")
    def try_list_route() -> JSONResponse:
        """The Try-it scenarios with their titles and the employee each one is about."""
        return send({"scenarios": try_list(ws)})

    @app.get("/api/portal/people")
    def people_route() -> JSONResponse:
        """The "Act as" choices: IDs and roles only, no names."""
        return send({"people": actions.people(ws), "act_as": app.state.act_as})

    @app.get("/api/portal/outbox")
    def outbox_route(
        request_id: Annotated[str | None, Query(pattern=r"^req-\d{8}-\d{4}$")] = None,
    ) -> JSONResponse:
        return send(outbox.outbox_page(ws, viewer(), request_id))

    @app.get("/api/portal/header")
    def header_route() -> JSONResponse:
        return send(live.header(ws))

    @app.get("/api/portal/runs")
    def runs_route() -> JSONResponse:
        return send(live.runs_list(ws, viewer()))

    @app.get("/api/portal/runs/current")
    def current_run_route() -> JSONResponse:
        return send(live.run_view(ws, viewer()))

    @app.get("/api/portal/runs/{run_id}")
    def run_route(run_id: str) -> JSONResponse:
        return send(live.run_view(ws, viewer(), run_id))

    @app.get("/api/portal/runs/{run_id}/trace")
    def run_trace_route(run_id: str) -> JSONResponse:
        return send(live.run_trace(ws, viewer(), run_id))

    @app.get("/api/portal/runs/{run_id}/replay")
    def replay_route(run_id: str) -> JSONResponse:
        return send(live.run_replay(ws, viewer(), run_id))

    @app.get("/api/portal/control")
    def control_route() -> JSONResponse:
        return send(live.control_records(ws, viewer()))

    @app.get("/api/portal/scoreboard")
    def scoreboard_route() -> JSONResponse:
        return send(live.scoreboard(ws, viewer()))

    @app.get("/api/live")
    async def live_feed(
        request: Request,
        after: Annotated[int | None, Query(ge=0)] = None,
        max_s: Annotated[float, Query(ge=0.2, le=LIVE_MAX_S)] = LIVE_MAX_S,
    ) -> StreamingResponse:
        """Server-sent events for the page's EventSource: `status` (a request changed),
        `record` (a record of the run in progress, HR users only), `control` (an "Act as"
        change, a stop, a reset or a tour scene) and `header`. The stream ends after
        `max_s` and the browser reconnects with the last status number. With no `after`
        and no Last-Event-ID, it starts after the newest event."""
        resume = request.headers.get("last-event-id", "")
        start = int(resume) if resume.isdigit() else after
        feed = LiveFeed(ws, start)
        await asyncio.to_thread(feed.prime)

        async def stream() -> Any:
            yield "retry: 1000\n\n"
            deadline = time.monotonic() + max_s
            queue: asyncio.Queue[str] = asyncio.Queue()

            def frame(event: str, data: Any, event_id: int | None) -> str:
                text = json.dumps(scrub(data, hide=hide), separators=(",", ":"))
                head = f"id: {event_id}\n" if event_id is not None else ""
                return f"{head}event: {event}\ndata: {text}\n\n"

            # Two pollers, so a database read that waits on the loop's write lock never holds
            # up a control record (a tour scene, a stop, a reset): the control files are read
            # on their own, and the database step skips them.
            async def control_task() -> None:
                while time.monotonic() < deadline:
                    for item in await asyncio.to_thread(feed.poll_control, viewer()):
                        await queue.put(frame(*item))
                    await asyncio.sleep(LIVE_POLL_S)

            async def database_task() -> None:
                while time.monotonic() < deadline:
                    for item in await asyncio.to_thread(feed.poll, viewer(), False):
                        await queue.put(frame(*item))
                    await asyncio.sleep(LIVE_POLL_S)

            tasks = [asyncio.create_task(control_task()), asyncio.create_task(database_task())]
            try:
                while time.monotonic() < deadline:
                    if await request.is_disconnected():
                        return
                    try:
                        yield await asyncio.wait_for(queue.get(), timeout=LIVE_POLL_S)
                    except TimeoutError:
                        continue
            finally:
                for task in tasks:
                    task.cancel()

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/act-as")
    def act_as_route(body: ActAs) -> JSONResponse:
        chosen = actions.check_person(ws, body.employee_id)
        before = app.state.act_as
        app.state.act_as = chosen
        control.append("act_as_changed", act_as_before=before, act_as=chosen, by="portal")
        v = viewer()
        return send({"employee_id": v.employee_id, "is_hr": v.is_hr, "label": v.label})

    @app.post("/api/chat", status_code=201)
    def chat_write(body: ChatIn) -> JSONResponse:
        written = actions.write_chat(
            ws,
            hr_user=app.state.act_as,
            session_id=session(),
            text=body.text,
            button=body.button,
            month=body.month,
        )
        return send(written, status_code=201)

    @app.post("/api/chat/confirm", status_code=201)
    def confirm_write(body: ConfirmIn) -> JSONResponse:
        written = actions.write_confirm(
            ws,
            hr_user=app.state.act_as,
            session_id=session(),
            proposal_id=body.proposal_id,
            slot_id=body.slot_id,
            decision=body.decision,
        )
        return send(written, status_code=201)

    @app.post("/api/stop")
    def stop_route() -> JSONResponse:
        stopped = actions.stop_run(ws, source="portal")
        control.append("portal_stop", run_id=stopped["run_id"], act_as=app.state.act_as)
        return send(stopped)

    @app.post("/api/reset")
    def reset_route(body: ResetIn) -> JSONResponse:
        if body.confirm != "reset":
            raise BadQuery('send {"confirm": "reset"} to reset the sandbox')
        done = actions.reset(ws)
        app.state.sessions.clear()
        control.append("portal_reset", archived=done["archived"], seed_digest=done["seed_digest"])
        return send(done)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-store"})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.post("/api/demo/try/{scenario_id}", status_code=201)
    def try_it(scenario_id: str) -> JSONResponse:
        written = drop_scenario(ws, scenario_id)
        return send({"scenario_id": scenario_id, "written": written}, status_code=201)

    return app


def try_list(ws: Workspace) -> list[dict[str, Any]]:
    found = []
    for scenario_id in sorted(TRY_IT):
        path = ws.scenarios / f"{scenario_id}.yaml"
        if not path.is_file():
            continue
        row = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        title = str(row.get("title") or "")
        found.append(
            {
                "scenario_id": scenario_id,
                "title": title,
                "layer": row.get("layer"),
                "employee_id": _try_employee(ws, row, title),
            }
        )
    return found


def _try_employee(ws: Workspace, row: dict[str, Any], title: str) -> str | None:
    """The employee a Try-it scenario is about. An email is about the employee whose official
    address sent it, and a sender not on record is about nobody: the page then shows every
    request, so the declined one is in view. A chat message is about the ID in its title."""
    senders = [str(m.get("from") or "") for m in row.get("inbox") or [] if m.get("from")]
    if not senders:
        focus = re.search(r"\bE\d{3}\b", title)
        return focus.group(0) if focus else None
    try:
        with ws.hr() as conn:
            hit = conn.execute(
                "SELECT employee_id FROM employees WHERE lower(official_email) = lower(?)",
                (senders[0],),
            ).fetchone()
    except sqlite3.Error:
        return None
    return hit[0] if hit else None


def drop_scenario(ws: Workspace, scenario_id: str) -> list[str]:
    """Write a scenario's prepared messages into the sandbox inbox, each as its sender.
    Only IDs in the Try-it set. Nothing is written if any file is already there."""
    path = ws.scenarios / f"{scenario_id}.yaml"
    if scenario_id not in TRY_IT or not path.is_file():
        raise NotFound(f"{scenario_id} is not a Try-it scenario")
    row = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    planned: list[tuple[Path, dict[str, Any]]] = []
    for key, folder in DROP_FOLDERS.items():
        for item in row.get(key) or []:
            item = dict(item)
            name = str(item.pop("file"))
            if Path(name).name != name or name.startswith("."):
                raise NotFound(f"{scenario_id} has a file name that is not plain")
            planned.append((ws.mailbox / folder / name, item))
    if not planned:
        raise NotFound(f"{scenario_id} has no prepared message")
    handled = ws.mailbox / "processed"
    for target, _ in planned:
        if target.exists() or (handled.is_dir() and any(handled.glob(f"*/{target.name}"))):
            raise Conflict(f"{target.name} is already in the mailbox; reset to try it again")
    for target, item in planned:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as out:
            out.write(json.dumps(item, indent=2))
    return [target.name for target, _ in planned]


def _recent_offset(path: Path, since: float) -> int:
    """The byte offset of the first record in a control trace written at or after `since`
    (seconds since the epoch), or the end of the file when there is none."""
    offset = 0
    try:
        with path.open("rb") as handle:
            for raw in handle:
                if not raw.endswith(b"\n"):
                    break
                try:
                    stamp = str(json.loads(raw).get("ts") or "")
                    when = datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
                except (ValueError, AttributeError):
                    when = None
                if when is not None and when >= since:
                    return offset
                offset += len(raw)
    except OSError:
        return 0
    return offset


class LiveFeed:
    """What one live-feed connection has sent: the last status event number and how far it
    has read the focus run's trace and each control trace. It starts at the end of every
    file, so a new connection sends only what happens next; the page reads the rest."""

    def __init__(self, ws: Workspace, after: int | None) -> None:
        self.ws = ws
        self.after = after
        self.run_id: str | None = None
        self.offsets: dict[Path, int] = {}
        self.header: dict[str, Any] | None = None
        self.heartbeat: dict[str, Any] | None = None

    def prime(self) -> None:
        self.heartbeat = reports.read_heartbeat(self.ws)
        if self.after is None:
            self.after = events.last_event(self.ws)
        self._after_a_reset()
        self.run_id = live.focus_run(self.ws)
        since = time.time() - CONTROL_REPLAY_S
        for path in self._files():
            if path.name.startswith("run-"):
                self.offsets[path] = path.stat().st_size if path.exists() else 0
            else:
                self.offsets[path] = _recent_offset(path, since)

    def _after_a_reset(self) -> None:
        """A reset seeds the agent database again, so event numbers start over at 1. A page
        that remembers a higher number would never hear the new events: start from 0."""
        if self.after and self.after > events.last_event(self.ws):
            self.after = 0

    def _files(self) -> list[Path]:
        files = list(control_files(self.ws.traces))
        if self.run_id is not None:
            files.append(self.ws.traces / f"{self.run_id}.jsonl")
        return files

    def _new_lines(self, path: Path) -> list[dict[str, Any]]:
        start = self.offsets.get(path, 0)
        try:
            with path.open("rb") as handle:
                handle.seek(start)
                data = handle.read()
        except OSError:
            return []
        end = data.rfind(b"\n") + 1
        self.offsets[path] = start + end
        out = []
        for raw in data[:end].split(b"\n"):
            if raw.strip():
                try:
                    out.append(json.loads(raw))
                except ValueError:
                    continue
        return out

    def poll_control(self, who: Viewer) -> list[tuple[str, Any, int | None]]:
        """New control records only (a stop, a reset, Act as, a tour scene). It reads no
        database, so a write lock held by the running loop never delays a tour scene; `poll`
        then skips what this already sent."""
        out: list[tuple[str, Any, int | None]] = []
        for path in control_files(self.ws.traces):
            for record in self._new_lines(path):
                record.pop("prev_hash", None)
                record.pop("hash", None)
                out.append(("control", record, None))
        return out

    def poll(self, who: Viewer, control: bool = True) -> list[tuple[str, Any, int | None]]:
        out: list[tuple[str, Any, int | None]] = []
        self._after_a_reset()
        page = events.events_since(self.ws, who, self.after)
        self.after = page["last"]
        for event in page["events"]:
            out.append(("status", event, self.after))
        focus = live.focus_run(self.ws)
        if focus != self.run_id:
            self.run_id = focus
            if focus is not None:
                self.offsets[self.ws.traces / f"{focus}.jsonl"] = 0
            out.append(("run", {"run_id": focus}, None))
        for path in self._files():
            is_run = path.name.startswith("run-")
            if (is_run and not who.is_hr) or (not is_run and not control):
                continue
            for record in self._new_lines(path):
                record.pop("prev_hash", None)
                record.pop("hash", None)
                out.append(("record" if is_run else "control", record, None))
        head = live.header(self.ws)
        if head != self.header:
            self.header = head
            out.append(("header", head, None))
        beat = reports.read_heartbeat(self.ws)
        if beat != self.heartbeat:
            # Only HR users see the Reports page, so only they get the change.
            self.heartbeat = beat
            if who.is_hr:
                out.append(("heartbeat", reports.heartbeat_view(beat), None))
        return out
