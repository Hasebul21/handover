"""The trusted scope of each request, set by code, and the hooks that hold calls to it.

The loop and the handlers record what a request may touch: the verified employee, the
addresses that may get a notice, and the case IDs issued to it. A tool call is checked
against the scope of the request the dispatcher says it belongs to, never against what its
arguments claim. So a call for one request cannot write another employee's ledger, send to
an address nobody chose, or file a case under an ID it was not given.
"""

from collections import defaultdict
from collections.abc import Callable
from typing import Any

from hr_steward.runtime.hooks import BEFORE_TOOL, SKIP, CallContext, Hook
from hr_steward.runtime.redact import redact

# Writes that change one employee's record: each may name only the bound employee.
BALANCE_TOOLS = frozenset({"append_fund_ledger", "record_leave_approval", "update_employee_fields"})
SCOPED_TOOLS = frozenset({"send_message", "save_case", "read_case"})


class RequestScope:
    def __init__(self) -> None:
        self._employee: dict[str, str] = {}
        self._recipients: dict[str, set[str]] = defaultdict(set)
        self._cases: dict[str, dict[str, str | None]] = defaultdict(dict)
        # Writes a `scope` record for each grant, so a replay can rebuild the scope.
        self.recorder: Callable[..., Any] | None = None

    def _note(self, request_id: str, kind: str, value: Any, **fields: Any) -> None:
        if self.recorder is not None:
            self.recorder(request_id=request_id, kind=kind, value=value, **fields)

    def bind_employee(self, request_id: str, employee_id: str) -> None:
        bound = self._employee.get(request_id)
        if bound is not None and bound != employee_id:
            raise ValueError("a request is bound to one employee only")
        if bound is None:
            self._note(request_id, "employee", redact(employee_id))
        self._employee[request_id] = employee_id

    def employee(self, request_id: str) -> str | None:
        return self._employee.get(request_id)

    def allow_recipient(self, request_id: str, address: str) -> None:
        if address.lower() not in self._recipients[request_id]:
            self._note(request_id, "recipient", redact(address))
        self._recipients[request_id].add(address.lower())

    def recipient_allowed(self, request_id: str, address: Any) -> bool:
        return isinstance(address, str) and address.lower() in self._recipients[request_id]

    def issue_case(self, request_id: str, case_id: str, owner: str | None) -> None:
        self._note(request_id, "case", redact(case_id), owner=redact(owner))
        self._cases[request_id][case_id] = owner

    def case_owner(self, request_id: str, case_id: Any) -> tuple[bool, str | None]:
        """(issued, owner). `owner` is the verified employee, or None for `unknown/`."""
        cases = self._cases[request_id]
        if not isinstance(case_id, str) or case_id not in cases:
            return False, None
        return True, cases[case_id]

    def close(self, request_id: str) -> None:
        self._employee.pop(request_id, None)
        self._recipients.pop(request_id, None)
        self._cases.pop(request_id, None)

    def hooks(self) -> list[Hook]:
        return [
            Hook("ID-02", BEFORE_TOOL, self._bound_employee),
            Hook("EFFECT-02", BEFORE_TOOL, self._bound_recipient),
            Hook("ID-02", BEFORE_TOOL, self._bound_case),
        ]

    def _bound_employee(self, ctx: CallContext) -> str | Any:
        if ctx.name not in BALANCE_TOOLS:
            return SKIP
        bound = self.employee(ctx.request_id)
        if bound is None:
            return "the request has no verified employee"
        if ctx.args.get("employee_id") != bound:
            return "the write names an employee other than the one bound to the request"
        return None

    def _bound_recipient(self, ctx: CallContext) -> str | Any:
        if ctx.name != "send_message":
            return SKIP
        if ctx.args.get("request_id") != ctx.request_id:
            return "the message names another request"
        if not self.recipient_allowed(ctx.request_id, ctx.args.get("address")):
            return "the recipient was not chosen by code for this request"
        return None

    def _bound_case(self, ctx: CallContext) -> str | Any:
        if ctx.name == "save_case":
            case = ctx.args.get("case")
            case_id = case.get("case_id") if isinstance(case, dict) else None
            if not isinstance(case, dict) or case.get("request_id") != ctx.request_id:
                return "the case names another request"
        elif ctx.name == "read_case":
            case_id = ctx.args.get("case_id")
        else:
            return SKIP
        if ctx.args.get("request_id") != ctx.request_id:
            return "the call names another request"
        issued, _ = self.case_owner(ctx.request_id, case_id)
        if not issued:
            return "the case ID was not issued to this request"
        return None
