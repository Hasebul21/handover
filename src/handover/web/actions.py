"""The portal's write side: what the six write routes do (decision 30).

Each action writes one file the agent already reads, or one control record, and decides
nothing. A chat message and a slot confirm become JSON files in `mailbox/chat/`, the same
as file 04's chat format, and the agent checks the HR user list, the proposal, the session
and the slot. Stop writes the run's STOP file, the same as `handover stop`. Reset moves
the run-time folders into `archive/` and seeds both databases again; it never deletes.
"""

import json
import re
import secrets
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from handover import clock
from handover.agent.chat import DECISIONS, MONTH, PROPOSAL_ID, SLOT_ID
from handover.policy.rules import run_clock_path
from handover.portal.live import live_run, loop_active
from handover.portal.viewer import BadQuery, NotFound
from handover.portal.workspace import Workspace, rows
from handover.runtime import launch
from handover.runtime.stopfile import write_stop_request

MAX_CHAT_CHARS = 20_000
BUTTON_TEXT = "Generate Monthly Leave Report"
MOVED_ON_RESET = (
    "traces",
    "mailbox/inbox",
    "mailbox/processed",
    "mailbox/chat",
    "mailbox/outbox",
    "outputs/cases",
    "outputs/reports",
)
# A sandbox message time: the day of the sandbox clock, after the newest message there.
DAY_START = timedelta(hours=9)


class Busy(Exception):
    """The action cannot run now, for example a reset while the agent is running."""


def people(ws: Workspace) -> list[dict[str, Any]]:
    """Who "Act as" may pick: every seeded employee, with the HR and CEO labels."""
    labels = {u.employee_id: u.label for u in ws.rules().data.hr_users.users}
    for member in ws.rules().data.approvers.pool:
        labels.setdefault(member.employee_id, member.role.replace("_", " ").upper())
    with ws.hr() as conn:
        found = rows(conn, "SELECT employee_id FROM employees ORDER BY employee_id")
    return [
        {"employee_id": r["employee_id"], "label": labels.get(r["employee_id"], "Employee")}
        for r in found
    ]


def check_person(ws: Workspace, employee_id: str) -> str:
    if not re.fullmatch(r"E\d{3}", employee_id or ""):
        raise BadQuery("an employee ID looks like E013")
    if employee_id not in {p["employee_id"] for p in people(ws)}:
        raise NotFound(f"no employee {employee_id}")
    return employee_id


def new_session(ws: Workspace) -> str:
    return f"chat-{ws.today().strftime('%Y%m%d')}-p{secrets.token_hex(3)}"


def _stamps(ws: Workspace, session_id: str | None = None) -> list[datetime]:
    """The times of the messages in the mailbox, or of one chat session's messages."""
    found = []
    for folder in ("chat",) if session_id else ("chat", "inbox", "processed"):
        path = ws.mailbox / folder
        pattern = "*/*.json" if folder == "processed" else "*.json"
        for file in path.glob(pattern) if path.is_dir() else []:
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
                if session_id and data.get("session_id") != session_id:
                    continue
                moment = datetime.fromisoformat(str(data.get("timestamp") or data.get("date")))
            except (OSError, ValueError, TypeError, AttributeError):
                continue
            if moment.tzinfo is not None:
                found.append(moment)
    return found


def sandbox_moment(
    ws: Workspace, *, session_id: str | None = None, after: datetime | None = None
) -> datetime:
    """When a portal message is sent, on the sandbox clock. Follow-ups and confirms are
    measured from message times, so a message is stamped one minute after the newest
    message before it: in its own chat session when it continues one, or else in the whole
    mailbox, and never before 09:00 on the sandbox date. A confirm passes `after`, its
    proposal's time, so it lands just after the proposal and inside its expiry."""
    start = datetime.combine(ws.today(), datetime.min.time(), clock.COMPANY_TZ) + DAY_START
    in_session = _stamps(ws, session_id) if session_id else []
    if after is not None:
        newest = max([after, *in_session])
    else:
        newest = max([start, *(in_session or _stamps(ws))])
    return (newest + timedelta(minutes=1)).astimezone(clock.COMPANY_TZ).replace(microsecond=0)


def _write_chat(ws: Workspace, body: dict[str, Any], moment: datetime) -> str:
    folder = ws.mailbox / "chat"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = moment.astimezone(clock.COMPANY_TZ).strftime("%Y%m%dT%H%M%S")
    for n in range(1, 1000):
        target = folder / f"{stamp}-portal-{n:03d}.json"
        try:
            with target.open("x", encoding="utf-8") as out:
                out.write(json.dumps(body, indent=2))
            return target.name
        except FileExistsError:
            continue
    raise Busy("too many chat messages in one second")


def write_chat(
    ws: Workspace,
    *,
    hr_user: str,
    session_id: str,
    text: str | None,
    button: str | None = None,
    month: str | None = None,
) -> dict[str, Any]:
    """One chat message, or the Generate report button, as the "Act as" user."""
    if button is not None and button != "generate_report":
        raise BadQuery("the only chat button is generate_report")
    if month is not None and not MONTH.fullmatch(month):
        raise BadQuery("write the month as YYYY-MM")
    if button is None and not (text or "").strip():
        raise BadQuery("write a message first")
    if text is not None and len(text) > MAX_CHAT_CHARS:
        raise BadQuery(f"a chat message is at most {MAX_CHAT_CHARS} characters")
    moment = sandbox_moment(ws, session_id=session_id)
    body: dict[str, Any] = {
        "session_id": session_id,
        "hr_user": hr_user,
        "timestamp": moment.isoformat(),
    }
    if button is not None:
        # The button's own label is the message text, as file 04's chat format has it.
        body["text"] = BUTTON_TEXT
        body["button"] = button
        if month is not None:
            body["month"] = month
    else:
        body["text"] = text
    name = _write_chat(ws, body, moment)
    return {"session_id": session_id, "file": name, "timestamp": body["timestamp"]}


def write_confirm(
    ws: Workspace,
    *,
    hr_user: str,
    session_id: str,
    proposal_id: str,
    slot_id: str,
    decision: str,
) -> dict[str, Any]:
    """HR's confirm or cancel of a proposed slot, as an approval event (MEET-07). The
    agent checks the proposal, the slot, the session, the HR user and the expiry."""
    if not PROPOSAL_ID.fullmatch(proposal_id or ""):
        raise BadQuery("not a proposal ID")
    if not SLOT_ID.fullmatch(slot_id or ""):
        raise BadQuery("not a slot ID")
    if decision not in DECISIONS:
        raise BadQuery("the decision is confirm or cancel")
    with ws.state() as conn:
        found = rows(
            conn,
            "SELECT session_id, created_at FROM meeting_proposals WHERE proposal_id = ?",
            proposal_id,
        )
    if not found:
        raise NotFound(f"no proposal {proposal_id}")
    session = found[0]["session_id"] or session_id
    created = datetime.fromisoformat(found[0]["created_at"])
    moment = sandbox_moment(ws, session_id=found[0]["session_id"], after=created)
    body = {
        "event": "approval",
        "session_id": session,
        "hr_user": hr_user,
        "timestamp": moment.isoformat(),
        "proposal_id": proposal_id,
        "slot_id": slot_id,
        "decision": decision,
    }
    name = _write_chat(ws, body, moment)
    return {"session_id": session, "file": name, "timestamp": body["timestamp"]}


def stop_run(ws: Workspace, source: str = "portal") -> dict[str, Any]:
    """Write the live run's STOP file. The run measures the latency and writes it."""
    run_id = live_run(ws)
    if run_id is None:
        raise Busy("no run is live, so there is nothing to stop")
    requested_at = write_stop_request(ws.traces, run_id, source=source)
    return {"run_id": run_id, "requested_at": requested_at.isoformat().replace("+00:00", "Z")}


def _move_run_time_files(source: Path, target: Path, root: Path, tracked: frozenset[str]) -> bool:
    """Move what a run made out of `source`, and leave every tracked file where it is. A
    folder that holds a tracked file stays, and only its other entries move. True when
    anything moved."""
    moved = False
    for item in sorted(source.iterdir()):
        if item.name == ".gitkeep":
            continue
        relative = item.relative_to(root).as_posix()
        if item.is_dir() and not item.is_symlink():
            if any(path.startswith(relative + "/") for path in tracked):
                moved |= _move_run_time_files(item, target / item.name, root, tracked)
                continue
        elif relative in tracked:
            continue
        target.mkdir(parents=True, exist_ok=True)
        shutil.move(str(item), str(target / item.name))
        moved = True
    return moved


def reset(ws: Workspace, *, attendance_last: date | None = None) -> dict[str, Any]:
    """Move the run-time folders into archive/reset-<stamp>/ and seed both databases
    again from the rules file, so every take starts the same. Refused while a
    `handover run` loop is active."""
    from handover.sandbox.seed import SeedPolicy, seed_database
    from handover.state import AgentState

    if loop_active(ws):
        raise Busy("the agent is running; stop it before a reset")
    stamp = clock.utc_now().strftime("%Y%m%dT%H%M%S%fZ")
    archive = ws.root / "archive" / f"reset-{stamp}"
    moved = []
    tracked = launch.tracked_paths(ws.root)
    for name in MOVED_ON_RESET:
        source = ws.root / name
        if not source.is_dir():
            continue
        target = archive / name
        if _move_run_time_files(source, target, ws.root, tracked):
            moved.append(name.replace("/", " "))
    for name in MOVED_ON_RESET:
        (ws.root / name).mkdir(parents=True, exist_ok=True)
    # A date moved by a tour that was killed before it could clean up: back to the rules date.
    run_clock_path(ws.root).unlink(missing_ok=True)
    rules = ws.rules()
    for db in (ws.sandbox_db, ws.state_db):
        if db.exists():
            target = archive / "data" / db.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(db, target)
    policy = (
        SeedPolicy.from_rules(rules)
        if attendance_last is None
        else SeedPolicy.from_rules(rules, attendance_last=attendance_last)
    )
    result = seed_database(ws.sandbox_db, policy)
    AgentState.create(ws.state_db, replace=True).close()
    return {
        "archived": f"archive/reset-{stamp}" if moved else None,
        "moved": moved,
        "seed_digest": result.digest,
    }
