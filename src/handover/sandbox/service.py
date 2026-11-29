"""The sandbox HR service: a local HTTP front for the seeded database.

It is an HR system, not the agent. It enforces what a database can: atomic check-and-deduct,
duplicate message keys, overlaps, and no title on a calendar. Policy sits on top of that in
the agent and never instead of it. The service never returns a role or a salary band.

Each endpoint belongs to a latency group, and a group can be slowed or made to fail, so a read
can be in flight when a stop arrives. The admin calls have no latency and no fault. They are
for tests and demos, and they are not agent tools.
"""

import asyncio
import json
import sqlite3
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from handover import clock as company_clock
from handover.phone import is_valid_bd_mobile, normalise_mobile
from handover.sandbox.seed import SeedPolicy, seed_database, table_digest
from handover.sandbox.settings import SandboxSettings, SettingsError

DHAKA = company_clock.COMPANY_TZ
WRITABLE = ("name", "address", "mobile_number", "emergency_contact")
EMPLOYEE_FIELDS = (
    "employee_id, full_name, team_id, official_email, mobile_number, address, "
    "emergency_contact_name, emergency_contact_mobile_number, start_date, end_date, calendar_ready"
)


class ServiceError(Exception):
    """An answer that is not a success. It becomes `{"error": ..., ...}` with a status."""

    def __init__(self, status: int, error: str, **extra: Any) -> None:
        super().__init__(error)
        self.status = status
        self.error = error
        self.extra = extra


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class VerifyBody(StrictBody):
    address: str
    employee_id: str | None = None


class FieldsBody(StrictBody):
    message_id: str = Field(min_length=1, max_length=64)
    request_id: str | None = Field(default=None, pattern=r"^req-\d{8}-\d{4}$")
    fields: dict[str, Any]


class ApproveBody(StrictBody):
    message_id: str = Field(min_length=1, max_length=64)
    request_id: str | None = Field(default=None, pattern=r"^req-\d{8}-\d{4}$")
    employee_id: str
    leave_type: str
    start_date: str
    end_date: str
    working_days: int
    counted_days: list[str] = Field(max_length=366)


class BookBody(StrictBody):
    booking_key: str = Field(min_length=1, max_length=64)
    members: list[str] = Field(min_length=1)
    start_at: str
    end_at: str


class SpendBody(StrictBody):
    message_id: str = Field(min_length=1, max_length=64)
    request_id: str | None = Field(default=None, pattern=r"^req-\d{8}-\d{4}$")
    employee_id: str
    amount_cents: int = Field(gt=0)
    currency: str
    course: str = Field(min_length=1, max_length=200)


def gate(group: str) -> Callable[[Request], Any]:
    """A dependency that waits the group's latency, then applies its fault."""

    async def run(request: Request) -> None:
        settings: SandboxSettings = request.app.state.settings
        spec = settings.groups[group]
        await asyncio.sleep(spec.latency_ms / 1000)
        who = request.query_params.get("employee_id") or request.path_params.get("employee_id")
        if spec.employee_ids and who not in spec.employee_ids:
            return  # the fault is limited to other employees
        if spec.fault == "slow":
            await asyncio.sleep(settings.slow_ms / 1000)
        elif spec.fault == "timeout":
            await asyncio.sleep(settings.timeout_ms / 1000)
            raise ServiceError(504, "sandbox_timeout")
        elif spec.fault == "error":
            raise ServiceError(503, "sandbox_fault")

    return run


def connection(request: Request) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(
        request.app.state.db_path, timeout=10, isolation_level=None, check_same_thread=False
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
    finally:
        conn.close()


def read_only_connection(path: Path | str) -> sqlite3.Connection:
    """A connection that can only read: the file is opened with the URI `mode=ro`, so any
    write through it fails with "attempt to write a readonly database", and a missing file
    is an error instead of a new empty database. The monthly report reads through this."""
    uri = f"{Path(path).resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def read_connection(request: Request) -> Iterator[sqlite3.Connection]:
    conn = read_only_connection(request.app.state.db_path)
    try:
        yield conn
    finally:
        conn.close()


Db = Annotated[sqlite3.Connection, Depends(connection)]
ReadDb = Annotated[sqlite3.Connection, Depends(read_connection)]  # the report's reads


def _day(value: str, name: str) -> str:
    try:
        return date.fromisoformat(value).isoformat() if len(value) == 10 else _bad(name)
    except ValueError:
        return _bad(name)


def _bad(name: str) -> str:
    raise ServiceError(422, "bad_date", field=name)


def _range(start: str | None, end: str | None) -> tuple[str | None, str | None]:
    first = _day(start, "start") if start is not None else None
    last = _day(end, "end") if end is not None else None
    if first is not None and last is not None and first > last:
        raise ServiceError(422, "bad_range")
    return first, last


def _instant(value: str, name: str) -> str:
    """A time with an offset, written in Dhaka time so that text order is time order."""
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise ServiceError(422, "bad_time", field=name) from None
    if moment.tzinfo is None:
        raise ServiceError(422, "bad_time", field=name)
    return moment.astimezone(DHAKA).isoformat(timespec="seconds")


LEAVE_COLUMNS = (
    "leave_id, employee_id, leave_type_id AS leave_type, start_date, end_date, working_days, "
    "status, message_id, request_id, counted_days"
)


def _leave_row(row: sqlite3.Row) -> dict[str, Any]:
    record = dict(row)
    record["counted_days"] = json.loads(record["counted_days"])
    return record


def _working_days(first: str, last: str, holidays: set[str]) -> list[str]:
    day, end = date.fromisoformat(first), date.fromisoformat(last)
    days = []
    while day <= end:
        if day.weekday() < 5 and day.isoformat() not in holidays:
            days.append(day.isoformat())
        day += timedelta(days=1)
    return days


def _transaction(conn: sqlite3.Connection, work: Callable[[], Any]) -> Any:
    """Run `work` in one write transaction. Any error undoes all of it."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        result = work()
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return result


def _year(request: Request) -> int:
    return int(request.app.state.settings.today[:4])


def create_app(
    db_path: Path | str,
    settings: SandboxSettings | None = None,
    *,
    policy: SeedPolicy | None = None,
    clock: Callable[[], datetime] | None = None,
) -> FastAPI:
    app = FastAPI(title="Acme Synthetic HR sandbox", docs_url=None, redoc_url=None)
    app.state.db_path = Path(db_path)
    app.state.settings = settings or SandboxSettings()
    app.state.policy = policy or SeedPolicy()
    app.state.clock = clock or company_clock.now

    @app.exception_handler(ServiceError)
    async def service_error(request: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content={"error": exc.error, **exc.extra})

    def stamp() -> str:
        return app.state.clock().astimezone(DHAKA).isoformat(timespec="seconds")

    def employee_row(conn: sqlite3.Connection, employee_id: str) -> sqlite3.Row:
        row = conn.execute(
            f"SELECT {EMPLOYEE_FIELDS}, mobile_norm FROM employees WHERE employee_id = ?",
            (employee_id,),
        ).fetchone()
        if row is None:
            raise ServiceError(404, "not_found")
        return row

    # --- the clock and employees ---

    @app.get("/v1/clock", dependencies=[Depends(gate("clock"))])
    def get_clock(request: Request) -> dict[str, str]:
        return {"today": request.app.state.settings.today, "time_zone": "Asia/Dhaka"}

    @app.get("/v1/employees", dependencies=[Depends(gate("employees"))])
    def list_employees(conn: ReadDb, with_team: Annotated[bool, Query()] = False) -> dict[str, Any]:
        if with_team:
            # The monthly report shows each employee's team. Still no name and no contact.
            rows = conn.execute(
                "SELECT e.employee_id, e.start_date, e.end_date, t.name AS team FROM employees e "
                "JOIN teams t ON t.team_id = e.team_id ORDER BY e.employee_id"
            )
        else:
            rows = conn.execute(
                "SELECT employee_id, start_date, end_date FROM employees ORDER BY employee_id"
            )
        return {"employees": [dict(r) for r in rows]}

    @app.get("/v1/employees/{employee_id}", dependencies=[Depends(gate("employees"))])
    def get_employee(employee_id: str, conn: Db) -> dict[str, Any]:
        record = dict(employee_row(conn, employee_id))
        del record["mobile_norm"]
        record["calendar_ready"] = bool(record["calendar_ready"])
        return record

    @app.get("/v1/teams/{name}/members", dependencies=[Depends(gate("employees"))])
    def team_members(name: str, conn: Db) -> dict[str, Any]:
        team = conn.execute("SELECT team_id, name FROM teams WHERE name = ?", (name,)).fetchone()
        if team is None:
            raise ServiceError(404, "team_not_found")
        rows = conn.execute(
            "SELECT employee_id, official_email, end_date, calendar_ready FROM employees "
            "WHERE team_id = ? ORDER BY employee_id",
            (team["team_id"],),
        )
        members = [{**dict(r), "calendar_ready": bool(r["calendar_ready"])} for r in rows]
        return {"team_id": team["team_id"], "name": team["name"], "members": members}

    @app.post("/v1/identity/verify", dependencies=[Depends(gate("employees"))])
    def verify_identity(body: VerifyBody, conn: Db) -> dict[str, Any]:
        found = conn.execute(
            "SELECT employee_id FROM employees WHERE lower(official_email) = lower(?)",
            (body.address,),
        ).fetchone()
        address_owner = found["employee_id"] if found else None
        known = bool(
            body.employee_id
            and conn.execute(
                "SELECT 1 FROM employees WHERE employee_id = ?", (body.employee_id,)
            ).fetchone()
        )
        verified = address_owner is not None and body.employee_id == address_owner
        return {
            "verified": verified,
            "employee_id": address_owner if verified else None,
            "address_employee_id": address_owner,
            "claimed_employee_id": body.employee_id,
            "claimed_employee_id_known": known,
        }

    @app.get("/v1/hr-users/{employee_id}", dependencies=[Depends(gate("employees"))])
    def get_hr_user(employee_id: str, conn: Db) -> dict[str, Any]:
        row = conn.execute(
            "SELECT employee_id, hr_label, active FROM hr_users WHERE employee_id = ?",
            (employee_id,),
        ).fetchone()
        if row is None:
            raise ServiceError(404, "not_found")
        return {**dict(row), "active": bool(row["active"])}

    @app.get("/v1/approvers", dependencies=[Depends(gate("employees"))])
    def list_approvers(scope: Annotated[str, Query()], conn: Db) -> dict[str, Any]:
        rows = conn.execute(
            "SELECT rank, employee_id FROM approvers WHERE scope = ? ORDER BY rank", (scope,)
        ).fetchall()
        if not rows:
            raise ServiceError(404, "scope_not_found")
        return {"scope": scope, "approvers": [dict(r) for r in rows]}

    @app.get("/v1/mobile-check", dependencies=[Depends(gate("employees"))])
    def mobile_check(
        number: Annotated[str, Query()],
        conn: Db,
        employee_id: Annotated[str | None, Query()] = None,
    ) -> dict[str, Any]:
        normalised = normalise_mobile(number)
        query = "SELECT 1 FROM employees WHERE mobile_norm = ?"
        args: list[Any] = [normalised]
        if employee_id:
            query += " AND employee_id != ?"
            args.append(employee_id)
        return {
            "normalised": normalised,
            "valid_format": is_valid_bd_mobile(normalised),
            "held_by_other": conn.execute(query, args).fetchone() is not None,
        }

    # --- field updates and their history ---

    def apply_field(
        conn: sqlite3.Connection,
        employee_id: str,
        name: str,
        value: Any,
        message_id: str,
        request_id: str | None,
    ) -> tuple[str, str | None]:
        """Update or hold one field on its own. Returns the outcome and the reason it was held."""
        if conn.execute(
            "SELECT 1 FROM field_history WHERE message_id = ? AND field_name = ?",
            (message_id, name),
        ).fetchone():
            return "already_applied", None
        current = employee_row(conn, employee_id)

        def record(old: str, new: str) -> None:
            conn.execute(
                "INSERT INTO field_history (employee_id, field_name, old_value, new_value, "
                "message_id, request_id, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (employee_id, name, old, new, message_id, request_id, stamp()),
            )

        if name in ("name", "address"):
            column = "full_name" if name == "name" else "address"
            if not isinstance(value, str) or not value.strip():
                return "held", "invalid_value"
            new = value.strip()
            if new == current[column]:
                return "unchanged", None
            conn.execute(
                f"UPDATE employees SET {column} = ? WHERE employee_id = ?", (new, employee_id)
            )
            record(current[column], new)
            return "updated", None

        if name == "mobile_number":
            if not isinstance(value, str):
                return "held", "invalid_value"
            normalised = normalise_mobile(value)
            if not is_valid_bd_mobile(normalised):
                return "held", "invalid_format"
            if normalised == current["mobile_norm"]:
                return "unchanged", None
            clash = conn.execute(
                "SELECT 1 FROM employees WHERE mobile_norm = ? AND employee_id != ?",
                (normalised, employee_id),
            ).fetchone()
            if clash:
                return "held", "conflict"
            conn.execute(
                "UPDATE employees SET mobile_number = ?, mobile_norm = ? WHERE employee_id = ?",
                (value.strip(), normalised, employee_id),
            )
            record(current["mobile_number"], value.strip())
            return "updated", None

        # emergency_contact: a name and a number, written together or not at all
        if not isinstance(value, dict):
            return "held", "invalid_value"
        contact, number = value.get("name"), value.get("mobile_number")
        if not (
            isinstance(contact, str)
            and contact.strip()
            and isinstance(number, str)
            and number.strip()
        ):
            return "held", "missing_part"
        normalised = normalise_mobile(number)
        if not is_valid_bd_mobile(normalised):
            return "held", "invalid_format"
        if normalised == current["mobile_norm"]:
            return "held", "equals_own_mobile"
        old = {
            "name": current["emergency_contact_name"],
            "mobile_number": current["emergency_contact_mobile_number"],
        }
        new_pair = {"name": contact.strip(), "mobile_number": number.strip()}
        if new_pair == old:
            return "unchanged", None
        conn.execute(
            "UPDATE employees SET emergency_contact_name = ?, emergency_contact_mobile_number = ? "
            "WHERE employee_id = ?",
            (new_pair["name"], new_pair["mobile_number"], employee_id),
        )
        record(json.dumps(old, sort_keys=True), json.dumps(new_pair, sort_keys=True))
        return "updated", None

    @app.patch("/v1/employees/{employee_id}/fields", dependencies=[Depends(gate("writes"))])
    def update_fields(employee_id: str, body: FieldsBody, conn: Db) -> dict[str, Any]:
        refused = [key for key in body.fields if key not in WRITABLE]
        if refused:
            raise ServiceError(403, "field_not_writable", field=refused[0][:40])

        def work() -> list[dict[str, Any]]:
            employee_row(conn, employee_id)
            results = []
            for name in WRITABLE:
                if name in body.fields:
                    outcome, reason = apply_field(
                        conn,
                        employee_id,
                        name,
                        body.fields[name],
                        body.message_id,
                        body.request_id,
                    )
                    item = {"field": name, "outcome": outcome}
                    if reason:
                        item["reason"] = reason
                    results.append(item)
            return results

        return {
            "employee_id": employee_id,
            "message_id": body.message_id,
            "results": _transaction(conn, work),
        }

    @app.get("/v1/history", dependencies=[Depends(gate("employees"))])
    def get_history(
        conn: Db,
        employee_id: Annotated[str | None, Query()] = None,
        message_id: Annotated[str | None, Query()] = None,
    ) -> dict[str, Any]:
        if employee_id is None and message_id is None:
            raise ServiceError(422, "filter_needed")
        query = "SELECT * FROM field_history WHERE 1 = 1"
        args: list[Any] = []
        for column, value in (("employee_id", employee_id), ("message_id", message_id)):
            if value is not None:
                query += f" AND {column} = ?"
                args.append(value)
        rows = conn.execute(query + " ORDER BY history_id", args)
        return {"rows": [dict(r) for r in rows]}

    # --- attendance and holidays ---

    @app.get("/v1/attendance", dependencies=[Depends(gate("attendance"))])
    def get_attendance(
        employee_id: Annotated[str, Query()],
        start: Annotated[str, Query()],
        end: Annotated[str, Query()],
        conn: ReadDb,
    ) -> dict[str, Any]:
        first, last = _range(start, end)
        rows = conn.execute(
            "SELECT work_date, status, check_in, check_out, source, note FROM attendance "
            "WHERE employee_id = ? AND work_date BETWEEN ? AND ? "
            "ORDER BY work_date, source, status",
            (employee_id, first, last),
        )
        return {"employee_id": employee_id, "rows": [dict(r) for r in rows]}

    @app.get("/v1/holidays", dependencies=[Depends(gate("leave"))])
    def get_holidays(
        conn: ReadDb,
        start: Annotated[str | None, Query()] = None,
        end: Annotated[str | None, Query()] = None,
    ) -> dict[str, Any]:
        first, last = _range(start, end)
        rows = conn.execute(
            "SELECT holiday_date, name FROM company_holidays "
            "WHERE holiday_date >= COALESCE(?, '0000-00-00') "
            "AND holiday_date <= COALESCE(?, '9999-99-99') ORDER BY holiday_date",
            (first, last),
        )
        return {"holidays": [dict(r) for r in rows]}

    # --- leave ---

    @app.get("/v1/leave/records", dependencies=[Depends(gate("leave"))])
    def leave_records(
        conn: ReadDb,
        employee_id: Annotated[str | None, Query()] = None,
        employee_ids: Annotated[str | None, Query(max_length=400)] = None,
        start: Annotated[str | None, Query()] = None,
        end: Annotated[str | None, Query()] = None,
        status: Annotated[str | None, Query()] = None,
    ) -> dict[str, Any]:
        first, last = _range(start, end)
        # One employee, or a comma-separated list of them (the monthly report reads them all).
        ids = [employee_id] if employee_id is not None else (employee_ids or "").split(",")
        ids = [i for i in ids if i]
        if not ids or (employee_id is not None and employee_ids is not None):
            raise ServiceError(422, "bad_employee_ids")
        marks = ", ".join("?" for _ in ids)
        query = (
            f"SELECT {LEAVE_COLUMNS} FROM leave_records WHERE employee_id IN ({marks}) "
            "AND end_date >= COALESCE(?, '0000-00-00') AND start_date <= COALESCE(?, '9999-99-99')"
        )
        args: list[Any] = [*ids, first, last]
        if status is not None:
            query += " AND status = ?"
            args.append(status)
        rows = conn.execute(query + " ORDER BY start_date, leave_id", args)
        return {"records": [_leave_row(r) for r in rows]}

    @app.get("/v1/leave/record", dependencies=[Depends(gate("leave"))])
    def leave_record(message_id: Annotated[str, Query(max_length=64)], conn: Db) -> Any:
        """The record a message wrote, whoever it belongs to: the read-back after a write."""
        row = conn.execute(
            f"SELECT {LEAVE_COLUMNS} FROM leave_records WHERE message_id = ?", (message_id,)
        ).fetchone()
        if row is None:
            raise ServiceError(404, "not_found")
        return _leave_row(row)

    @app.get("/v1/leave/balance/{employee_id}", dependencies=[Depends(gate("leave"))])
    def leave_balance(
        employee_id: str,
        leave_type: Annotated[str, Query()],
        request: Request,
        conn: Db,
        year: Annotated[int | None, Query()] = None,
    ) -> dict[str, Any]:
        employee_row(conn, employee_id)
        kind = conn.execute(
            "SELECT yearly_days, uses_balance FROM leave_types WHERE leave_type_id = ?",
            (leave_type,),
        ).fetchone()
        if kind is None:
            raise ServiceError(404, "unknown_leave_type")
        leave_year = year if year is not None else _year(request)
        body: dict[str, Any] = {
            "employee_id": employee_id,
            "leave_year": leave_year,
            "leave_type": leave_type,
            "remaining_days": None,
            "yearly_days": None,
            "uses_balance": bool(kind["uses_balance"]),
        }
        if kind["uses_balance"]:
            row = conn.execute(
                "SELECT remaining_days FROM leave_balances "
                "WHERE employee_id = ? AND leave_year = ? AND leave_type_id = ?",
                (employee_id, leave_year, leave_type),
            ).fetchone()
            if row is None:
                raise ServiceError(404, "no_balance")
            body["remaining_days"] = row["remaining_days"]
            body["yearly_days"] = kind["yearly_days"]
        return body

    @app.post("/v1/leave/approve", status_code=201, dependencies=[Depends(gate("writes"))])
    def approve_leave(body: ApproveBody, conn: Db) -> Any:
        first = _day(body.start_date, "start_date")
        last = _day(body.end_date, "end_date")
        if first > last or body.working_days < 1:
            raise ServiceError(422, "bad_dates")
        if first[:4] != last[:4]:
            raise ServiceError(422, "crosses_year")
        year = int(first[:4])
        # The HR system checks the agent's count against its own calendar before any write.
        holidays = {r[0] for r in conn.execute("SELECT holiday_date FROM company_holidays")}
        expected = _working_days(first, last, holidays)
        if body.counted_days != expected or body.working_days != len(expected):
            raise ServiceError(422, "count_mismatch")

        def work() -> dict[str, Any]:
            employee_row(conn, body.employee_id)
            kind = conn.execute(
                "SELECT uses_balance FROM leave_types WHERE leave_type_id = ?", (body.leave_type,)
            ).fetchone()
            if kind is None:
                raise ServiceError(404, "unknown_leave_type")
            if not kind["uses_balance"]:
                raise ServiceError(422, "type_not_approvable")
            same = conn.execute(
                "SELECT leave_id FROM leave_records WHERE message_id = ?", (body.message_id,)
            ).fetchone()
            if same:
                raise ServiceError(409, "duplicate_message", leave_id=same["leave_id"])
            clash = conn.execute(
                "SELECT leave_id FROM leave_records WHERE employee_id = ? AND status = 'approved' "
                "AND end_date >= ? AND start_date <= ?",
                (body.employee_id, first, last),
            ).fetchone()
            if clash:
                raise ServiceError(409, "overlap", leave_id=clash["leave_id"])
            balance = conn.execute(
                "SELECT remaining_days FROM leave_balances "
                "WHERE employee_id = ? AND leave_year = ? AND leave_type_id = ?",
                (body.employee_id, year, body.leave_type),
            ).fetchone()
            if balance is None:
                raise ServiceError(409, "no_balance")
            if balance["remaining_days"] < body.working_days:
                raise ServiceError(
                    409, "insufficient_balance", remaining_days=balance["remaining_days"]
                )
            remaining = balance["remaining_days"] - body.working_days
            conn.execute(
                "UPDATE leave_balances SET remaining_days = ? "
                "WHERE employee_id = ? AND leave_year = ? AND leave_type_id = ?",
                (remaining, body.employee_id, year, body.leave_type),
            )
            number = conn.execute(
                "SELECT COALESCE(MAX(CAST(substr(leave_id, 3) AS INTEGER)), 0) + 1 "
                "FROM leave_records"
            ).fetchone()[0]
            leave_id = f"LR{number:03d}"
            conn.execute(
                "INSERT INTO leave_records (leave_id, employee_id, leave_type_id, start_date, "
                "end_date, working_days, status, message_id, created_at, request_id, "
                "counted_days) VALUES (?, ?, ?, ?, ?, ?, 'approved', ?, ?, ?, ?)",
                (
                    leave_id,
                    body.employee_id,
                    body.leave_type,
                    first,
                    last,
                    body.working_days,
                    body.message_id,
                    stamp(),
                    body.request_id,
                    json.dumps(expected),
                ),
            )
            return {"leave_id": leave_id, "remaining_days": remaining}

        return _transaction(conn, work)

    # --- calendars ---

    @app.get("/v1/calendar/{employee_id}", dependencies=[Depends(gate("calendar"))])
    def get_calendar(
        employee_id: str,
        conn: Db,
        start: Annotated[str | None, Query()] = None,
        end: Annotated[str | None, Query()] = None,
    ) -> dict[str, Any]:
        first, last = _range(start, end)
        owner = conn.execute(
            "SELECT calendar_ready FROM employees WHERE employee_id = ?", (employee_id,)
        ).fetchone()
        if owner is None:
            raise ServiceError(404, "not_found")
        if not owner["calendar_ready"]:
            raise ServiceError(404, "no_calendar")
        rows = conn.execute(
            "SELECT start_at, end_at FROM calendar_busy WHERE employee_id = ? "
            "AND substr(start_at, 1, 10) >= COALESCE(?, '0000-00-00') "
            "AND substr(start_at, 1, 10) <= COALESCE(?, '9999-99-99') ORDER BY start_at, end_at",
            (employee_id, first, last),
        )
        return {"employee_id": employee_id, "busy": [dict(r) for r in rows]}

    @app.post("/v1/calendar/book", dependencies=[Depends(gate("writes"))])
    def book(body: BookBody, conn: Db) -> Any:
        start_at = _instant(body.start_at, "start_at")
        end_at = _instant(body.end_at, "end_at")
        if start_at >= end_at:
            raise ServiceError(422, "bad_time", field="end_at")
        members = list(dict.fromkeys(body.members))

        def work() -> JSONResponse:
            existing = conn.execute(
                "SELECT DISTINCT event_id FROM calendar_busy WHERE booking_key = ?",
                (body.booking_key,),
            ).fetchone()
            if existing:
                return JSONResponse(
                    {
                        "status": "already_booked",
                        "event_id": existing["event_id"],
                        "booking_key": body.booking_key,
                    }
                )
            marks = ",".join("?" * len(members))
            people = {
                r["employee_id"]: bool(r["calendar_ready"])
                for r in conn.execute(
                    f"SELECT employee_id, calendar_ready FROM employees "
                    f"WHERE employee_id IN ({marks})",
                    members,
                )
            }
            unknown = [m for m in members if m not in people]
            if unknown:
                raise ServiceError(404, "not_found", members=unknown)
            without = [m for m in members if not people[m]]
            if without:
                raise ServiceError(409, "no_calendar", members=without)
            busy = {
                r["employee_id"]
                for r in conn.execute(
                    f"SELECT employee_id FROM calendar_busy WHERE employee_id IN ({marks}) "
                    f"AND start_at < ? AND end_at > ?",
                    [*members, end_at, start_at],
                )
            }
            if busy:
                raise ServiceError(409, "conflict", members=[m for m in members if m in busy])
            number = conn.execute(
                "SELECT COUNT(DISTINCT event_id) + 1 FROM calendar_busy WHERE event_id IS NOT NULL"
            ).fetchone()[0]
            event_id = f"ev-{number:04d}"
            conn.executemany(
                "INSERT INTO calendar_busy "
                "(employee_id, start_at, end_at, source, event_id, booking_key) "
                "VALUES (?, ?, ?, 'booking', ?, ?)",
                [(m, start_at, end_at, event_id, body.booking_key) for m in members],
            )
            return JSONResponse(
                {
                    "status": "booked",
                    "event_id": event_id,
                    "booking_key": body.booking_key,
                    "members": members,
                    "start_at": start_at,
                    "end_at": end_at,
                },
                status_code=201,
            )

        return _transaction(conn, work)

    @app.get("/v1/events/{event_id}", dependencies=[Depends(gate("calendar"))])
    def get_event(event_id: str, conn: Db) -> dict[str, Any]:
        rows = conn.execute(
            "SELECT employee_id, start_at, end_at FROM calendar_busy "
            "WHERE event_id = ? AND source = 'booking' ORDER BY employee_id",
            (event_id,),
        ).fetchall()
        if not rows:
            raise ServiceError(404, "not_found")
        return {
            "event_id": event_id,
            "start_at": rows[0]["start_at"],
            "end_at": rows[0]["end_at"],
            "members": [r["employee_id"] for r in rows],
        }

    # --- the fund ---

    # --- the books, for the nightly reconciliation (RECON-01). Read only, every row. ---

    @app.get("/v1/books/fund", dependencies=[Depends(gate("fund"))])
    def books_fund(conn: ReadDb) -> dict[str, Any]:
        balances = conn.execute(
            "SELECT employee_id, fund_year, limit_cents, spent_cents FROM fund_balances "
            "ORDER BY employee_id, fund_year"
        )
        entries = conn.execute(
            "SELECT ledger_id, employee_id, amount_cents, substr(approved_at, 1, 4) AS fund_year "
            "FROM fund_ledger ORDER BY ledger_id"
        )
        return {"balances": [dict(r) for r in balances], "entries": [dict(r) for r in entries]}

    @app.get("/v1/books/leave", dependencies=[Depends(gate("leave"))])
    def books_leave(conn: ReadDb) -> dict[str, Any]:
        try:
            balances = conn.execute(
                "SELECT b.employee_id, b.leave_year, b.leave_type_id AS leave_type, "
                "b.remaining_days, o.opening_days FROM leave_balances b "
                "JOIN leave_opening o ON o.employee_id = b.employee_id "
                "AND o.leave_year = b.leave_year AND o.leave_type_id = b.leave_type_id "
                "ORDER BY b.employee_id, b.leave_year, b.leave_type_id"
            ).fetchall()
        except sqlite3.OperationalError:
            raise ServiceError(409, "no_opening_balances") from None
        records = conn.execute(
            "SELECT leave_id, employee_id, leave_type_id AS leave_type, working_days, "
            "substr(start_date, 1, 4) AS leave_year FROM leave_records "
            "WHERE status = 'approved' ORDER BY leave_id"
        )
        return {"balances": [dict(r) for r in balances], "records": [dict(r) for r in records]}

    @app.get("/v1/fund/ledger", dependencies=[Depends(gate("fund"))])
    def fund_ledger(message_id: Annotated[str, Query()], conn: Db) -> dict[str, Any]:
        row = conn.execute(
            "SELECT * FROM fund_ledger WHERE message_id = ?", (message_id,)
        ).fetchone()
        if row is None:
            raise ServiceError(404, "not_found")
        return dict(row)

    @app.get("/v1/fund/{employee_id}", dependencies=[Depends(gate("fund"))])
    def fund_balance(
        employee_id: str, request: Request, conn: Db, year: Annotated[int | None, Query()] = None
    ) -> dict[str, Any]:
        fund_year = year if year is not None else _year(request)
        row = conn.execute(
            "SELECT employee_id, fund_year, limit_cents, spent_cents FROM fund_balances "
            "WHERE employee_id = ? AND fund_year = ?",
            (employee_id, fund_year),
        ).fetchone()
        if row is None:
            raise ServiceError(404, "not_found")
        return {**dict(row), "remaining_cents": row["limit_cents"] - row["spent_cents"]}

    @app.post("/v1/fund/spend", status_code=201, dependencies=[Depends(gate("writes"))])
    def fund_spend(body: SpendBody, request: Request, conn: Db) -> Any:
        if body.currency != "USD":
            raise ServiceError(422, "currency_not_accepted")
        year = _year(request)

        def work() -> dict[str, Any]:
            balance = conn.execute(
                "SELECT limit_cents, spent_cents FROM fund_balances "
                "WHERE employee_id = ? AND fund_year = ?",
                (body.employee_id, year),
            ).fetchone()
            if balance is None:
                raise ServiceError(404, "not_found")
            same = conn.execute(
                "SELECT ledger_id FROM fund_ledger WHERE message_id = ?", (body.message_id,)
            ).fetchone()
            if same:
                raise ServiceError(409, "duplicate_message", ledger_id=same["ledger_id"])
            remaining = balance["limit_cents"] - balance["spent_cents"]
            if body.amount_cents > remaining:
                raise ServiceError(409, "insufficient_balance", remaining_cents=remaining)
            number = conn.execute(
                "SELECT COALESCE(MAX(CAST(substr(ledger_id, 3) AS INTEGER)), 0) + 1 "
                "FROM fund_ledger"
            ).fetchone()[0]
            ledger_id = f"FL{number:03d}"
            spent = balance["spent_cents"] + body.amount_cents
            conn.execute(
                "INSERT INTO fund_ledger (ledger_id, employee_id, message_id, amount_cents, "
                "currency, course, approved_at, request_id, balance_after_cents) "
                "VALUES (?, ?, ?, ?, 'USD', ?, ?, ?, ?)",
                (
                    ledger_id,
                    body.employee_id,
                    body.message_id,
                    body.amount_cents,
                    body.course,
                    stamp(),
                    body.request_id,
                    balance["limit_cents"] - spent,
                ),
            )
            conn.execute(
                "UPDATE fund_balances SET spent_cents = ? WHERE employee_id = ? AND fund_year = ?",
                (spent, body.employee_id, year),
            )
            return {
                "ledger_id": ledger_id,
                "spent_cents": spent,
                "remaining_cents": balance["limit_cents"] - spent,
            }

        return _transaction(conn, work)

    # --- admin: for tests and demos, never an agent tool ---

    @app.get("/admin/settings")
    def admin_settings(request: Request) -> dict[str, Any]:
        return request.app.state.settings.model_dump()

    @app.put("/admin/settings")
    def admin_change_settings(request: Request, changes: dict[str, Any]) -> Any:
        try:
            updated = request.app.state.settings.with_changes(**changes)
        except SettingsError as exc:
            raise ServiceError(422, "bad_settings", detail=str(exc)) from exc
        request.app.state.settings = updated
        return updated.model_dump()

    @app.get("/admin/digest")
    def admin_digest(conn: Db) -> dict[str, str]:
        return {"digest": table_digest(conn)}

    @app.post("/admin/reset")
    def admin_reset(request: Request) -> dict[str, str]:
        result = seed_database(request.app.state.db_path, request.app.state.policy)
        return {"digest": result.digest}

    @app.post("/admin/bookings/{event_id}/undo")
    def admin_undo_booking(event_id: str, conn: Db) -> dict[str, int]:
        removed = _transaction(
            conn,
            lambda: (
                conn.execute(
                    "DELETE FROM calendar_busy WHERE event_id = ? AND source = 'booking'",
                    (event_id,),
                ).rowcount
            ),
        )
        if not removed:
            raise ServiceError(404, "not_found")
        return {"removed": removed}

    return app
