"""Tool adapters for the sandbox HR system. Every call goes out through the dispatcher.

The transport is in-process by default (`httpx.ASGITransport` over the sandbox app and its
database file), so a run needs no second process. `remote` talks to a served sandbox.

A business answer, such as "not found", "duplicate" or "not enough left", is a completed
call with a status in its data. Only a technical failure raises `ToolError`: a timeout, an
unreachable sandbox or a 5xx. The client timeout bounds every call, so a hung system
cannot hold a request. Summaries are written by code and hold no name, address or text.
"""

import asyncio
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from hr_steward.runtime.tools import ToolError, ToolRegistry, ToolResult
from hr_steward.sandbox.seed import SeedPolicy
from hr_steward.sandbox.service import create_app
from hr_steward.sandbox.settings import SandboxSettings

EMPLOYEE_ID = re.compile(r"E\d{3}")
MESSAGE_KEY = re.compile(r"[A-Za-z0-9@:._+-]{1,64}")
REQUEST_ID = re.compile(r"req-\d{8}-\d{4}")
READ_TIMEOUT_S = 5.0
WRITE_TIMEOUT_S = 10.0
SANDBOX_TOOLS = ("find_employee", "get_fund_balance", "append_fund_ledger")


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
        client = httpx.AsyncClient(transport=transport, base_url="http://sandbox.invalid")
        return cls(client, **timeouts)

    @classmethod
    def remote(cls, base_url: str, **timeouts: float) -> "SandboxClient":
        return cls(httpx.AsyncClient(base_url=base_url), **timeouts)

    async def aclose(self) -> None:
        await self._client.aclose()

    def register(self, registry: ToolRegistry) -> None:
        registry.register_declared("find_employee", self.find_employee)
        registry.register_declared("get_fund_balance", self.get_fund_balance)
        registry.register_declared("append_fund_ledger", self.append_fund_ledger)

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
            return ToolResult(summary=f"employee {lookup} {found}", data={"record": record})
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
