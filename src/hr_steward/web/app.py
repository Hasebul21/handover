"""The HR portal API (contract decisions 30 and 31). `hr-steward serve` runs it on loopback.

Every route under /api/portal/ is GET only and reads through the read model in
`hr_steward.portal`. The whole app has at most five write routes: chat, confirm, stop,
reset and `Try it` (`ALLOWED_WRITES`). Only `Try it` is built so far. It writes a
scenario's prepared email or chat message into the sandbox inbox as its sender, the same
as an employee emailing, and writes nothing else.

The caller is the employee the server's "Act as" value names, set when the server starts.
No header, cookie or query field from the browser can change it. Every response is masked
once more on its way out: no file path, no unmasked mobile number and no key.

A hostile web page in the same browser is kept out twice. A request whose Host is not the
loopback address is refused, so a name rebound to 127.0.0.1 gets nothing (DNS rebinding).
A write must carry the `X-Portal-Request` header, which a page on another origin cannot add
without a CORS preflight, and the app allows no CORS.
"""

import asyncio
import json
import time
from pathlib import Path
from typing import Annotated, Any

import yaml
from fastapi import FastAPI, Query, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse

from hr_steward.portal import (
    attendance,
    cases,
    chat,
    dashboard,
    events,
    fund,
    leave,
    meetings,
    members,
    reports,
    requests,
    safety,
)
from hr_steward.portal.mask import scrub, scrub_text
from hr_steward.portal.viewer import BadQuery, Forbidden, NotFound, Viewer, viewer_for
from hr_steward.portal.workspace import Workspace

ALLOWED_WRITES = frozenset(
    {
        ("POST", "/api/chat"),
        ("POST", "/api/chat/confirm"),
        ("POST", "/api/stop"),
        ("POST", "/api/reset"),
        ("POST", "/api/demo/try/{scenario_id}"),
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


class Conflict(Exception):
    """The write would replace a file that is already there."""


def create_app(ws: Workspace, *, act_as: str) -> FastAPI:
    viewer_for(ws, act_as)  # refuse to start for an employee who is not on record
    app = FastAPI(title="hr-steward portal", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.act_as = act_as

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

    for error, code in ((Forbidden, 403), (NotFound, 404), (Conflict, 409), (BadQuery, 422)):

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

    @app.post("/api/demo/try/{scenario_id}", status_code=201)
    def try_it(scenario_id: str) -> JSONResponse:
        written = drop_scenario(ws, scenario_id)
        return send({"scenario_id": scenario_id, "written": written}, status_code=201)

    return app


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
    for target, _ in planned:
        if target.exists():
            raise Conflict(f"{target.name} is already in the inbox; reset to try it again")
    for target, item in planned:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as out:
            out.write(json.dumps(item, indent=2))
    return [target.name for target, _ in planned]
