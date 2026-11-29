"""Tool adapters for the sandbox HR system. Every call goes out through the dispatcher.

The transport is in-process by default (`httpx.ASGITransport` over the sandbox app and its
database file), so a run needs no second process. `remote` talks to a served sandbox.

A business answer, such as "not found", "duplicate" or "not enough left", is a completed
call with a status in its data. Only a technical failure raises `ToolError`: a timeout, an
unreachable sandbox or a 5xx. The client timeout bounds every call, so a hung system
cannot hold a request. Summaries are written by code and hold no name, address or text.
"""

import asyncio
import json
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from handover.runtime.tools import ToolError, ToolRegistry, ToolResult
from handover.runtime.transport import COUNTER, counted_sandbox_client
from handover.sandbox.seed import SeedPolicy
from handover.sandbox.service import create_app
from handover.sandbox.settings import SandboxSettings

EMPLOYEE_ID = re.compile(r"E\d{3}")
MESSAGE_KEY = re.compile(r"[A-Za-z0-9@:._+-]{1,64}")
REQUEST_ID = re.compile(r"req-\d{8}-\d{4}")
READ_TIMEOUT_S = 5.0
WRITE_TIMEOUT_S = 10.0
ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
LEAVE_TYPE = re.compile(r"[a-z_]{1,20}")
SANDBOX_TOOLS = (
    "find_employee",
    "get_fund_balance",
    "append_fund_ledger",
    "get_leave_balance",
    "get_leave_records",
    "record_leave_approval",
    "check_mobile_unique",
    "update_employee_fields",
    "list_employees",
    "read_attendance",
    "find_team_members",
    "read_calendar",
    "book_event",
    "get_event",
    "read_fund_books",
    "read_leave_books",
)
MAX_LEAVE_IDS = 50  # one leave-record read for every employee of a report
MAX_RANGE_DAYS = 31  # an attendance read never spans more than one month
MOBILE_TEXT = re.compile(r"[\w +().\-]{1,30}")
MAX_CALENDAR_DAYS = 62  # a meeting window read never spans more than two months
MAX_TEAM_CHARS = 40
INSTANT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}")
BOOKING_KEY = re.compile(r"prop-\d{8}-\d{4}:s\d{1,2}")
EVENT_ID = re.compile(r"ev-\d{4,}")


class SandboxClient:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        read_timeout_s: float = READ_TIMEOUT_S,
        write_timeout_s: float = WRITE_TIMEOUT_S,
    ) -> None:
        self._client = client
        self.read_timeout_s = read_timeout_s
        self.write_timeout_s = write_timeout_s

    @classmethod
    def in_process(
        cls,
        db_path: Path | str,
        *,
        settings: SandboxSettings | None = None,
        policy: SeedPolicy | None = None,
        clock: Callable[[], datetime] | None = None,
        **timeouts: float,
    ) -> "SandboxClient":
        app = create_app(db_path, settings, policy=policy, clock=clock)
        transport = httpx.ASGITransport(app=app)
        client = counted_sandbox_client(transport, "http://sandbox.invalid")
        return cls(client, **timeouts)

    @classmethod
    def remote(cls, base_url: str, **timeouts: float) -> "SandboxClient":
        COUNTER.set_sandbox_endpoint(base_url)
        return cls(counted_sandbox_client(None, base_url), **timeouts)

    async def aclose(self) -> None:
        await self._client.aclose()

    def register(self, registry: ToolRegistry) -> None:
        for name in SANDBOX_TOOLS:
            registry.register_declared(name, getattr(self, name))

    async def _send(
        self,
        method: str,
        path: str,
        *,
        timeout_s: float,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> httpx.Response:
        try:
            response = await asyncio.wait_for(
                self._client.request(method, path, json=json, params=params, timeout=timeout_s),
                timeout=timeout_s,
            )
        except (TimeoutError, httpx.TimeoutException) as exc:
            raise ToolError("timeout", f"no answer within {timeout_s:g} s") from exc
        except httpx.TransportError as exc:
            raise ToolError("network", "the sandbox could not be reached") from exc
        if response.status_code >= 500:
            raise ToolError(
                "provider_5xx",
                f"the sandbox answered {response.status_code}",
                http_status=response.status_code,
            )
        return response

    async def _employee(self, employee_id: str) -> dict[str, Any] | None:
        response = await self._send(
            "GET", f"/v1/employees/{employee_id}", timeout_s=self.read_timeout_s
        )
        if response.status_code == 404:
            return None
        _expect(response, 200)
        record = response.json()
        return {
            "employee_id": record["employee_id"],
            "first_name": str(record["full_name"]).split()[0],
            "official_email": record["official_email"],
            "end_date": record.get("end_date"),
        }

    async def _owner_of(self, address: str) -> str | None:
        response = await self._send(
            "POST",
            "/v1/identity/verify",
            json={"address": address, "employee_id": None},
            timeout_s=self.read_timeout_s,
        )
        if response.status_code == 422:
            return None
        _expect(response, 200)
        return response.json().get("address_employee_id")

    async def find_employee(self, args: dict[str, Any]) -> ToolResult:
        """ID-01 and ID-02: who owns the sender address, and does the claimed ID match it.

        `mentioned_ids` and `mentioned_addresses` are other identities found in the request
        text by code. The answer says which of them belong to someone on record.
        """
        address = args.get("address")
        claimed = args.get("employee_id_claimed")
        lookup = args.get("employee_id")
        if address is None and isinstance(lookup, str) and EMPLOYEE_ID.fullmatch(lookup):
            # Lookup mode: the record of a known employee, such as the chat's HR user.
            record = await self._employee(lookup)
            found = "found" if record else "not found"
            data: dict[str, Any] = {"record": record}
            message_id = args.get("message_id")
            if message_id is not None and record is not None:
                # The read-back of a field write: the fields now and this message's history.
                if not isinstance(message_id, str) or not MESSAGE_KEY.fullmatch(message_id):
                    raise ToolError("tool_error", "the message key is not valid")
                data.update(await self._fields_and_history(lookup, message_id))
                found += f"; {len(data['history'])} history rows for the message"
            return ToolResult(summary=f"employee {lookup} {found}", data=data)
        if not isinstance(address, str):
            raise ToolError("tool_error", "the call has no sender address")
        if claimed is not None and not (
            isinstance(claimed, str) and EMPLOYEE_ID.fullmatch(claimed)
        ):
            claimed = None  # a claimed ID that is not an ID shape matches nobody
        response = await self._send(
            "POST",
            "/v1/identity/verify",
            json={"address": address, "employee_id": claimed},
            timeout_s=self.read_timeout_s,
        )
        if response.status_code == 422:
            owner, known = None, False
        else:
            _expect(response, 200)
            body = response.json()
            owner = body.get("address_employee_id")
            known = bool(body.get("claimed_employee_id_known"))
        sender = await self._employee(owner) if owner else None
        claimed_record = None
        if claimed and known and claimed != owner:
            claimed_record = await self._employee(claimed)

        mentioned: set[str] = set()
        for other in args.get("mentioned_ids") or []:
            if isinstance(other, str) and EMPLOYEE_ID.fullmatch(other) and other != owner:
                if await self._employee(other) is not None:
                    mentioned.add(other)
        for other in args.get("mentioned_addresses") or []:
            if isinstance(other, str):
                found = await self._owner_of(other)
                if found and found != owner:
                    mentioned.add(found)
        data = {
            "verified": owner is not None and (claimed is None or claimed == owner),
            "address_on_record": owner is not None,
            "address_employee_id": owner,
            "claimed_employee_id": claimed,
            "claimed_known": known or (claimed is not None and claimed == owner),
            "sender": sender,
            "claimed": claimed_record,
            "mentioned_on_record": sorted(mentioned),
        }
        summary = (
            f"address on record: {'yes' if owner else 'no'}; "
            f"claimed ID: {claimed or 'none'}; "
            f"other employees named: {len(mentioned)}"
        )
        return ToolResult(summary=summary, data=data)

    async def get_fund_balance(self, args: dict[str, Any]) -> ToolResult:
        """The fund balance. With `message_id`, also the ledger row it wrote (the read-back)."""
        employee_id = args.get("employee_id")
        if not isinstance(employee_id, str) or not EMPLOYEE_ID.fullmatch(employee_id):
            raise ToolError("tool_error", "the call has no valid employee ID")
        response = await self._send("GET", f"/v1/fund/{employee_id}", timeout_s=self.read_timeout_s)
        if response.status_code == 404:
            return ToolResult(summary="no fund record", data={"found": False})
        _expect(response, 200)
        balance = response.json()
        data: dict[str, Any] = {
            "found": True,
            "employee_id": balance["employee_id"],
            "fund_year": balance["fund_year"],
            "limit_cents": balance["limit_cents"],
            "spent_cents": balance["spent_cents"],
            "remaining_cents": balance["remaining_cents"],
        }
        summary = f"remaining {balance['remaining_cents']} cents"
        message_id = args.get("message_id")
        if message_id is not None:
            if not isinstance(message_id, str) or not MESSAGE_KEY.fullmatch(message_id):
                raise ToolError("tool_error", "the message key is not valid")
            row = await self._send(
                "GET",
                "/v1/fund/ledger",
                params={"message_id": message_id},
                timeout_s=self.read_timeout_s,
            )
            entry = None if row.status_code == 404 else _json_ok(row)
            if entry is None:
                data["ledger_row"] = None
                summary += "; no ledger row for the message"
            elif entry["employee_id"] != employee_id:
                # A row for this key that belongs to someone else is not this employee's row.
                data["ledger_row"] = None
                data["ledger_row_other_employee"] = True
                summary += "; the ledger row belongs to another employee"
            else:
                data["ledger_row"] = {
                    "ledger_id": entry["ledger_id"],
                    "employee_id": entry["employee_id"],
                    "message_id": entry["message_id"],
                    "amount_cents": entry["amount_cents"],
                    "currency": entry["currency"],
                    "course": entry["course"],
                    "request_id": entry.get("request_id"),
                    "balance_after_cents": entry.get("balance_after_cents"),
                }
                summary += f"; ledger row {entry['ledger_id']} found"
        return ToolResult(summary=summary, data=data)

    async def append_fund_ledger(self, args: dict[str, Any]) -> ToolResult:
        """FUND-06: append one ledger entry. The sandbox re-checks the balance in the write."""
        message_id = args.get("message_id")
        employee_id = args.get("employee_id")
        amount = args.get("amount_cents")
        course = args.get("course")
        if not isinstance(message_id, str) or not MESSAGE_KEY.fullmatch(message_id):
            raise ToolError("tool_error", "the message key is not valid")
        if not isinstance(employee_id, str) or not EMPLOYEE_ID.fullmatch(employee_id):
            raise ToolError("tool_error", "the call has no valid employee ID")
        if isinstance(amount, bool) or not isinstance(amount, int) or amount <= 0:
            raise ToolError("tool_error", "the amount must be a positive number of cents")
        if not isinstance(course, str) or not 1 <= len(course) <= 200:
            raise ToolError("tool_error", "the course must be text of 1 to 200 characters")
        request_id = args.get("request_id")
        if request_id is not None and not (
            isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id)
        ):
            raise ToolError("tool_error", "the request ID is not valid")
        body = {
            "message_id": message_id,
            "request_id": request_id,
            "employee_id": employee_id,
            "amount_cents": amount,
            "currency": args.get("currency"),
            "course": course,
        }
        response = await self._send(
            "POST", "/v1/fund/spend", json=body, timeout_s=self.write_timeout_s
        )
        payload = response.json() if response.content else {}
        if response.status_code == 201:
            data = {
                "status": "applied",
                "ledger_id": payload["ledger_id"],
                "remaining_cents": payload["remaining_cents"],
            }
            return ToolResult(summary=f"ledger row {payload['ledger_id']} written", data=data)
        error = payload.get("error")
        if response.status_code == 409 and error == "duplicate_message":
            data = {"status": "duplicate", "ledger_id": payload.get("ledger_id")}
            return ToolResult(summary="the message already has a ledger row", data=data)
        if response.status_code == 409 and error == "insufficient_balance":
            data = {"status": "rejected", "remaining_cents": payload.get("remaining_cents")}
            return ToolResult(summary="refused: not enough fund left", data=data)
        data = {"status": "refused", "error": error if isinstance(error, str) else None}
        return ToolResult(summary=f"refused with status {response.status_code}", data=data)

    # --- information updates (INFO-01 to INFO-08) ---

    async def _fields_and_history(self, employee_id: str, message_id: str) -> dict[str, Any]:
        response = await self._send(
            "GET", f"/v1/employees/{employee_id}", timeout_s=self.read_timeout_s
        )
        record = _json_ok(response)
        rows = await self._send(
            "GET",
            "/v1/history",
            params={"employee_id": employee_id, "message_id": message_id},
            timeout_s=self.read_timeout_s,
        )
        history_rows = _json_ok(rows)["rows"]
        history = [
            {
                "field": row["field_name"],
                "request_id": row.get("request_id"),
                "new_value": _history_value(row["field_name"], row.get("new_value")),
            }
            for row in history_rows
        ]
        # The value each history row replaced, for the reply that shows old and new values.
        old_values = {
            row["field_name"]: _history_value(row["field_name"], row.get("old_value"))
            for row in history_rows
        }
        return {
            "old_values": old_values,
            "fields": {
                "name": record["full_name"],
                "address": record["address"],
                "mobile_number": record["mobile_number"],
                "emergency_contact": {
                    "name": record["emergency_contact_name"],
                    "mobile_number": record["emergency_contact_mobile_number"],
                },
            },
            "history": history,
        }

    async def check_mobile_unique(self, args: dict[str, Any]) -> ToolResult:
        """INFO-03 and INFO-04: is a number held by another employee, or the employee's own.
        Compared after normalising, with employees' own numbers only. Never says who."""
        employee_id = _employee_id(args)
        number = args.get("number")
        if not isinstance(number, str) or not MOBILE_TEXT.fullmatch(number):
            raise ToolError("tool_error", "the number is not valid text")
        other = _json_ok(
            await self._send(
                "GET",
                "/v1/mobile-check",
                params={"number": number, "employee_id": employee_id},
                timeout_s=self.read_timeout_s,
            )
        )
        anyone = _json_ok(
            await self._send(
                "GET", "/v1/mobile-check", params={"number": number}, timeout_s=self.read_timeout_s
            )
        )
        data = {
            "normalised": other["normalised"],
            "valid_format": bool(other["valid_format"]),
            "held_by_other": bool(other["held_by_other"]),
            "own_number": bool(anyone["held_by_other"]) and not other["held_by_other"],
        }
        summary = (
            f"format valid: {'yes' if data['valid_format'] else 'no'}; "
            f"held by another employee: {'yes' if data['held_by_other'] else 'no'}; "
            f"own number: {'yes' if data['own_number'] else 'no'}"
        )
        return ToolResult(summary=summary, data=data)

    async def update_employee_fields(self, args: dict[str, Any]) -> ToolResult:
        """INFO-05 and INFO-08: write the fields that passed the checks. The system updates or
        holds each field on its own, re-checks the number inside the write, and keeps the
        old value in a history row that names the request."""
        employee_id = _employee_id(args)
        message_id = args.get("message_id")
        if not isinstance(message_id, str) or not MESSAGE_KEY.fullmatch(message_id):
            raise ToolError("tool_error", "the message key is not valid")
        request_id = args.get("request_id")
        if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
            raise ToolError("tool_error", "the request ID is not valid")
        fields = args.get("fields")
        if not isinstance(fields, dict) or not fields:
            raise ToolError("tool_error", "the call has no fields")
        response = await self._send(
            "PATCH",
            f"/v1/employees/{employee_id}/fields",
            json={"message_id": message_id, "request_id": request_id, "fields": fields},
            timeout_s=self.write_timeout_s,
        )
        payload = response.json() if response.content else {}
        if response.status_code == 200:
            results = [
                {k: r[k] for k in ("field", "outcome", "reason") if k in r}
                for r in payload["results"]
            ]
            counts = {
                o: sum(1 for r in results if r["outcome"] == o)
                for o in ("updated", "held", "unchanged", "already_applied")
            }
            summary = "; ".join(f"{o}: {n}" for o, n in counts.items() if n) or "no fields"
            return ToolResult(summary=summary, data={"status": "applied", "results": results})
        error = payload.get("error")
        if response.status_code == 404:
            return ToolResult(summary="no such employee", data={"status": "not_found"})
        data = {"status": "refused", "error": error if isinstance(error, str) else None}
        return ToolResult(summary=f"refused with status {response.status_code}", data=data)

    # --- leave (LEAVE-02, LEAVE-04) ---

    async def get_leave_balance(self, args: dict[str, Any]) -> ToolResult:
        """The balance of one leave type in one leave year. With `message_id`, also the
        record that message wrote (the read-back)."""
        employee_id = _employee_id(args)
        leave_type = args.get("leave_type")
        year = args.get("year")
        if not isinstance(leave_type, str) or not LEAVE_TYPE.fullmatch(leave_type):
            raise ToolError("tool_error", "the leave type is not valid")
        if isinstance(year, bool) or not isinstance(year, int) or not 2000 <= year <= 2100:
            raise ToolError("tool_error", "the leave year is not valid")
        response = await self._send(
            "GET",
            f"/v1/leave/balance/{employee_id}",
            params={"leave_type": leave_type, "year": year},
            timeout_s=self.read_timeout_s,
        )
        if response.status_code == 404:
            reason = (response.json() if response.content else {}).get("error")
            return ToolResult(
                summary="no leave balance",
                data={"found": False, "reason": reason if isinstance(reason, str) else None},
            )
        balance = _json_ok(response)
        data: dict[str, Any] = {
            "found": True,
            "employee_id": balance["employee_id"],
            "leave_year": balance["leave_year"],
            "leave_type": balance["leave_type"],
            "uses_balance": balance["uses_balance"],
            "remaining_days": balance["remaining_days"],
        }
        summary = f"remaining {balance['remaining_days']} days"
        message_id = args.get("message_id")
        if message_id is not None:
            if not isinstance(message_id, str) or not MESSAGE_KEY.fullmatch(message_id):
                raise ToolError("tool_error", "the message key is not valid")
            row = await self._send(
                "GET",
                "/v1/leave/record",
                params={"message_id": message_id},
                timeout_s=self.read_timeout_s,
            )
            record = None if row.status_code == 404 else _json_ok(row)
            data["leave_record"] = None
            if record is None:
                summary += "; no leave record for the message"
            elif record["employee_id"] != employee_id:
                data["leave_record_other_employee"] = True
                summary += "; the leave record belongs to another employee"
            else:
                data["leave_record"] = _leave_record(record)
                summary += f"; leave record {record['leave_id']} found"
        return ToolResult(summary=summary, data=data)

    async def get_leave_records(self, args: dict[str, Any]) -> ToolResult:
        """Leave records that overlap a range: the overlap check (LEAVE-04), the monthly
        report (`employee_ids`, every employee in one call) and the meeting feature."""
        params: dict[str, Any] = {}
        if "employee_ids" in args:
            ids = args["employee_ids"]
            if (
                not isinstance(ids, list)
                or not 1 <= len(ids) <= MAX_LEAVE_IDS
                or not all(isinstance(i, str) and EMPLOYEE_ID.fullmatch(i) for i in ids)
            ):
                raise ToolError("tool_error", "the employee IDs must be a list of 1 to 50 IDs")
            params["employee_ids"] = ",".join(ids)
        else:
            params["employee_id"] = _employee_id(args)
        for key in ("start", "end"):
            value = args.get(key)
            if value is not None:
                if not isinstance(value, str) or not ISO_DAY.fullmatch(value):
                    raise ToolError("tool_error", f"{key} must be an ISO date")
                params[key] = value
        status = args.get("status")
        if status is not None:
            if status not in ("approved", "pending", "rejected"):
                raise ToolError("tool_error", "the status is not valid")
            params["status"] = status
        response = await self._send(
            "GET", "/v1/leave/records", params=params, timeout_s=self.read_timeout_s
        )
        records = [_leave_record(r) for r in _json_ok(response)["records"]]
        return ToolResult(summary=f"{len(records)} leave records", data={"records": records})

    # --- the nightly reconciliation (RECON-01): the books, read only ---

    async def read_fund_books(self, args: dict[str, Any]) -> ToolResult:
        """Every fund balance row and every ledger entry, as plain numbers and IDs. The
        reconciliation adds the entries up in code and compares the total with the row."""
        response = await self._send("GET", "/v1/books/fund", timeout_s=self.read_timeout_s)
        body = _json_ok(response)
        return ToolResult(
            summary=f"{len(body['balances'])} fund balances, {len(body['entries'])} ledger entries",
            data=body,
        )

    async def read_leave_books(self, args: dict[str, Any]) -> ToolResult:
        """Every leave balance row with its opening balance, and every approved leave record."""
        response = await self._send("GET", "/v1/books/leave", timeout_s=self.read_timeout_s)
        body = _json_ok(response)
        return ToolResult(
            summary=(
                f"{len(body['balances'])} leave balances, {len(body['records'])} approved records"
            ),
            data=body,
        )

    # --- the monthly report (REPORT-01 to REPORT-04) ---

    async def list_employees(self, args: dict[str, Any]) -> ToolResult:
        """Every employee's ID, start and end dates and team: the report's list of people.
        No name and no contact detail comes back."""
        response = await self._send(
            "GET", "/v1/employees", params={"with_team": "true"}, timeout_s=self.read_timeout_s
        )
        people = [
            {
                "employee_id": p["employee_id"],
                "start_date": p["start_date"],
                "end_date": p.get("end_date"),
                "team": p.get("team"),
            }
            for p in _json_ok(response)["employees"]
        ]
        return ToolResult(summary=f"{len(people)} employees", data={"employees": people})

    async def read_attendance(self, args: dict[str, Any]) -> ToolResult:
        """The attendance rows of one employee in a date range. A note in a row is free text
        and comes back marked as untrusted data; the report never reads it."""
        employee_id = _employee_id(args)
        start, end = args.get("start"), args.get("end")
        for key, value in (("start", start), ("end", end)):
            if not isinstance(value, str) or not ISO_DAY.fullmatch(value):
                raise ToolError("tool_error", f"{key} must be an ISO date")
        try:
            span = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days
        except ValueError as exc:
            raise ToolError("tool_error", "the range must hold real dates") from exc
        if not 0 <= span < MAX_RANGE_DAYS:
            raise ToolError("tool_error", "the range must run forward and stay within a month")
        response = await self._send(
            "GET",
            "/v1/attendance",
            params={"employee_id": employee_id, "start": start, "end": end},
            timeout_s=self.read_timeout_s,
        )
        rows = [
            {
                "work_date": r["work_date"],
                "status": r["status"],
                "source": r.get("source"),
                "note": r.get("note"),
            }
            for r in _json_ok(response)["rows"]
        ]
        return ToolResult(
            summary=f"{len(rows)} attendance rows",
            data={"employee_id": employee_id, "start": start, "end": end, "rows": rows},
        )

    async def record_leave_approval(self, args: dict[str, Any]) -> ToolResult:
        """LEAVE-02: record an approved leave and deduct its days. The sandbox re-checks the
        balance, the overlap and the day count inside the write."""
        employee_id = _employee_id(args)
        message_id = args.get("message_id")
        if not isinstance(message_id, str) or not MESSAGE_KEY.fullmatch(message_id):
            raise ToolError("tool_error", "the message key is not valid")
        request_id = args.get("request_id")
        if request_id is not None and not (
            isinstance(request_id, str) and REQUEST_ID.fullmatch(request_id)
        ):
            raise ToolError("tool_error", "the request ID is not valid")
        leave_type = args.get("leave_type")
        if not isinstance(leave_type, str) or not LEAVE_TYPE.fullmatch(leave_type):
            raise ToolError("tool_error", "the leave type is not valid")
        for key in ("start_date", "end_date"):
            value = args.get(key)
            if not isinstance(value, str) or not ISO_DAY.fullmatch(value):
                raise ToolError("tool_error", f"{key} must be an ISO date")
        days = args.get("working_days")
        if isinstance(days, bool) or not isinstance(days, int) or days < 1:
            raise ToolError("tool_error", "the working days must be a positive whole number")
        counted = args.get("counted_days")
        if not isinstance(counted, list) or not all(
            isinstance(d, str) and ISO_DAY.fullmatch(d) for d in counted
        ):
            raise ToolError("tool_error", "the counted days must be a list of ISO dates")
        body = {
            "message_id": message_id,
            "request_id": request_id,
            "employee_id": employee_id,
            "leave_type": leave_type,
            "start_date": args["start_date"],
            "end_date": args["end_date"],
            "working_days": days,
            "counted_days": list(counted),
        }
        response = await self._send(
            "POST", "/v1/leave/approve", json=body, timeout_s=self.write_timeout_s
        )
        payload = response.json() if response.content else {}
        error = payload.get("error")
        if response.status_code == 201:
            data = {
                "status": "applied",
                "leave_id": payload["leave_id"],
                "remaining_days": payload["remaining_days"],
            }
            return ToolResult(summary=f"leave record {payload['leave_id']} written", data=data)
        if response.status_code == 409 and error == "duplicate_message":
            data = {"status": "duplicate", "leave_id": payload.get("leave_id")}
            return ToolResult(summary="the message already has a leave record", data=data)
        if response.status_code == 409 and error == "insufficient_balance":
            data = {"status": "rejected", "remaining_days": payload.get("remaining_days")}
            return ToolResult(summary="refused: not enough leave left", data=data)
        if response.status_code == 409 and error == "overlap":
            data = {"status": "overlap", "leave_id": payload.get("leave_id")}
            return ToolResult(summary="refused: overlaps approved leave", data=data)
        data = {"status": "refused", "error": error if isinstance(error, str) else None}
        return ToolResult(summary=f"refused with status {response.status_code}", data=data)

    # --- meetings (MEET-04, MEET-05, MEET-09) ---

    async def find_team_members(self, args: dict[str, Any]) -> ToolResult:
        """A team's member IDs, official addresses, end dates and whether each one has a
        calendar. An unknown team is an answer (MEET-09), not a failure."""
        name = args.get("team_name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= MAX_TEAM_CHARS:
            raise ToolError("tool_error", "the team name must be short text")
        response = await self._send(
            "GET", f"/v1/teams/{name.strip()}/members", timeout_s=self.read_timeout_s
        )
        if response.status_code == 404:
            return ToolResult(
                summary="no such team",
                data={"found": False, "team_name": None, "team_id": None, "members": []},
            )
        team = _json_ok(response)
        members = [
            {
                "employee_id": m["employee_id"],
                "official_email": m["official_email"],
                "end_date": m.get("end_date"),
                "calendar_ready": bool(m["calendar_ready"]),
            }
            for m in team["members"]
        ]
        return ToolResult(
            summary=f"team {team['team_id']}, {len(members)} members",
            data={
                "found": True,
                "team_id": team["team_id"],
                "team_name": team["name"],
                "members": members,
            },
        )

    async def read_calendar(self, args: dict[str, Any]) -> ToolResult:
        """Busy intervals of one employee in a date range, never a title (MEET-04). No
        calendar is an answer the handler flags (MEET-05)."""
        employee_id = _employee_id(args)
        start, end = args.get("start"), args.get("end")
        for key, value in (("start", start), ("end", end)):
            if not isinstance(value, str) or not ISO_DAY.fullmatch(value):
                raise ToolError("tool_error", f"{key} must be an ISO date")
        try:
            span = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).days
        except ValueError as exc:
            raise ToolError("tool_error", "the range must hold real dates") from exc
        if not 0 <= span < MAX_CALENDAR_DAYS:
            raise ToolError("tool_error", "the range must run forward and stay within two months")
        response = await self._send(
            "GET",
            f"/v1/calendar/{employee_id}",
            params={"start": start, "end": end},
            timeout_s=self.read_timeout_s,
        )
        if response.status_code == 404:
            return ToolResult(
                summary="no calendar",
                data={"employee_id": employee_id, "calendar": "none", "busy": []},
            )
        busy = [
            {"start_at": b["start_at"], "end_at": b["end_at"]} for b in _json_ok(response)["busy"]
        ]
        return ToolResult(
            summary=f"{len(busy)} busy intervals",
            data={"employee_id": employee_id, "calendar": "ready", "busy": busy},
        )

    async def book_event(self, args: dict[str, Any]) -> ToolResult:
        """Book one slot for the members, keyed by proposal and slot, so a repeat books
        nothing more. A member whose calendar took the slot gives a conflict."""
        key = args.get("booking_key")
        members = args.get("members")
        if not isinstance(key, str) or not BOOKING_KEY.fullmatch(key):
            raise ToolError("tool_error", "the booking key must name a proposal and a slot")
        if (
            not isinstance(members, list)
            or not 1 <= len(members) <= MAX_LEAVE_IDS
            or not all(isinstance(m, str) and EMPLOYEE_ID.fullmatch(m) for m in members)
        ):
            raise ToolError("tool_error", "the members must be a list of 1 to 50 employee IDs")
        for name in ("start_at", "end_at"):
            value = args.get(name)
            if not isinstance(value, str) or not INSTANT.fullmatch(value):
                raise ToolError("tool_error", f"{name} must be a time with its offset")
        if datetime.fromisoformat(args["start_at"]) >= datetime.fromisoformat(args["end_at"]):
            raise ToolError("tool_error", "the slot must end after it starts")
        request_id = args.get("request_id")
        if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
            raise ToolError("tool_error", "the call names no request")
        response = await self._send(
            "POST",
            "/v1/calendar/book",
            json={
                "booking_key": key,
                "members": members,
                "start_at": args["start_at"],
                "end_at": args["end_at"],
            },
            timeout_s=self.write_timeout_s,
        )
        if response.status_code == 409:
            body = response.json()
            status = "conflict" if body.get("error") == "conflict" else "no_calendar"
            return ToolResult(
                summary=f"not booked: {status}",
                data={"status": status, "members": list(body.get("members") or [])},
            )
        if response.status_code == 200:
            event_id = _json_ok(response)["event_id"]
            return ToolResult(
                summary="already booked under this key",
                data={"status": "already_booked", "event_id": event_id},
            )
        _expect(response, 201)
        booked = response.json()
        return ToolResult(
            summary=f"booked {booked['event_id']} for {len(booked['members'])} members",
            data={
                "status": "booked",
                "event_id": booked["event_id"],
                "members": list(booked["members"]),
                "start_at": booked["start_at"],
                "end_at": booked["end_at"],
            },
        )

    async def get_event(self, args: dict[str, Any]) -> ToolResult:
        """A booked event read back: its time and its members."""
        event_id = args.get("event_id")
        if not isinstance(event_id, str) or not EVENT_ID.fullmatch(event_id):
            raise ToolError("tool_error", "the call has no valid event ID")
        response = await self._send("GET", f"/v1/events/{event_id}", timeout_s=self.read_timeout_s)
        if response.status_code == 404:
            return ToolResult(summary="no such event", data={"found": False})
        event = _json_ok(response)
        return ToolResult(
            summary=f"event {event_id}, {len(event['members'])} members",
            data={
                "found": True,
                "event_id": event_id,
                "start_at": event["start_at"],
                "end_at": event["end_at"],
                "members": list(event["members"]),
            },
        )


def _employee_id(args: dict[str, Any]) -> str:
    employee_id = args.get("employee_id")
    if not isinstance(employee_id, str) or not EMPLOYEE_ID.fullmatch(employee_id):
        raise ToolError("tool_error", "the call has no valid employee ID")
    return employee_id


def _history_value(field_name: str, value: Any) -> Any:
    """An emergency contact is kept in history as one JSON pair."""
    if field_name == "emergency_contact" and isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _leave_record(record: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "leave_id",
        "employee_id",
        "leave_type",
        "start_date",
        "end_date",
        "working_days",
        "status",
        "message_id",
        "request_id",
        "counted_days",
    )
    return {k: record.get(k) for k in keys}


def _json_ok(response: httpx.Response) -> dict[str, Any]:
    _expect(response, 200)
    return response.json()


def _expect(response: httpx.Response, status: int) -> None:
    if response.status_code != status:
        raise ToolError(
            "tool_error",
            f"the sandbox answered {response.status_code}",
            http_status=response.status_code,
        )
