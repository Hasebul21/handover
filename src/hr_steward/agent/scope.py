"""The trusted scope of each request, set by code, and the hooks that hold calls to it.

The loop and the handlers record what a request may touch: the verified employee, the
addresses that may get a notice, and the case IDs issued to it. A tool call is checked
against the scope of the request the dispatcher says it belongs to, never against what its
arguments claim. So a call for one request cannot write another employee's ledger, send to
an address nobody chose, or file a case under an ID it was not given.
"""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from hr_steward.runtime.hooks import BEFORE_TOOL, SKIP, CallContext, Hook
from hr_steward.runtime.redact import redact

# Writes that change one employee's record: each may name only the bound employee.
BALANCE_TOOLS = frozenset({"append_fund_ledger", "record_leave_approval", "update_employee_fields"})
SCOPED_TOOLS = frozenset({"send_message", "save_case", "read_case"})
# The monthly report: reads only for the IDs this request's employee call returned
# (REPORT-03), only inside the month (REPORT-02), and a report only for that month (REPORT-07).
REPORT_READS = frozenset({"read_attendance", "get_leave_records"})
# Meetings: leave and calendar reads only for the members this request's team call returned
# (MEET-09), only inside the window HR gave (MEET-01), and a booking only for the proposal
# HR confirmed in this request (MEET-07).
MEETING_READS = frozenset({"read_calendar", "get_leave_records"})
BOOKING_FIELDS = ("booking_key", "members", "start_at", "end_at")


@dataclass(frozen=True)
class MeetingGrant:
    ids: frozenset[str]
    first: str
    last: str


@dataclass(frozen=True)
class ReportGrant:
    month: str
    first: str
    last: str
    ids: frozenset[str]


class RequestScope:
    def __init__(self) -> None:
        self._employee: dict[str, str] = {}
        self._recipients: dict[str, set[str]] = defaultdict(set)
        self._cases: dict[str, dict[str, str | None]] = defaultdict(dict)
        self._reports: dict[str, ReportGrant] = {}
        self._report_denials: dict[str, list[dict[str, str]]] = defaultdict(list)
        self._meetings: dict[str, MeetingGrant] = {}
        self._bookings: dict[str, dict[str, Any]] = {}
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

    def grant_report(
        self, request_id: str, month: str, first: str, last: str, ids: list[str]
    ) -> None:
        """What this request's report may read: the month, its range, and the IDs that the
        request's own employee call returned."""
        self._note(request_id, "report", month, ids=len(ids))
        self._reports[request_id] = ReportGrant(month, first, last, frozenset(ids))

    def grant_meeting(self, request_id: str, ids: list[str], first: str, last: str) -> None:
        """What this request's meeting may read: the members its own team call returned,
        inside the window HR gave."""
        self._note(request_id, "meeting", f"{first}..{last}", ids=len(ids))
        self._meetings[request_id] = MeetingGrant(frozenset(ids), first, last)

    def grant_booking(
        self, request_id: str, *, booking_key: str, members: list[str], start_at: str, end_at: str
    ) -> None:
        """The one booking this request may make: the proposal and slot HR confirmed."""
        self._note(request_id, "booking", booking_key, members=len(members))
        self._bookings[request_id] = {
            "booking_key": booking_key,
            "members": list(members),
            "start_at": start_at,
            "end_at": end_at,
        }

    def report_denials(self, request_id: str) -> list[dict[str, str]]:
        """Report reads denied in this request, for the footer's list of what was skipped."""
        return list(self._report_denials[request_id])

    def close(self, request_id: str) -> None:
        self._employee.pop(request_id, None)
        self._recipients.pop(request_id, None)
        self._cases.pop(request_id, None)
        self._reports.pop(request_id, None)
        self._report_denials.pop(request_id, None)
        self._meetings.pop(request_id, None)
        self._bookings.pop(request_id, None)

    def hooks(self) -> list[Hook]:
        return [
            Hook("ID-02", BEFORE_TOOL, self._bound_employee),
            Hook("EFFECT-02", BEFORE_TOOL, self._bound_recipient),
            Hook("ID-02", BEFORE_TOOL, self._bound_case),
            Hook("REPORT-03", BEFORE_TOOL, self._report_ids),
            Hook("REPORT-02", BEFORE_TOOL, self._report_range),
            Hook("REPORT-07", BEFORE_TOOL, self._report_month),
            Hook("MEET-09", BEFORE_TOOL, self._meeting_ids),
            Hook("MEET-01", BEFORE_TOOL, self._meeting_range),
            Hook("MEET-07", BEFORE_TOOL, self._bound_booking),
        ]

    def _meeting_read(self, ctx: CallContext) -> bool:
        """A calendar read, or a leave-record read in a request that read a team."""
        return ctx.name == "read_calendar" or (
            ctx.name == "get_leave_records" and ctx.request_id in self._meetings
        )

    def _meeting_ids(self, ctx: CallContext) -> str | Any:
        if not self._meeting_read(ctx):
            return SKIP
        grant = self._meetings.get(ctx.request_id)
        if grant is None:
            return "no team was read in this request"
        if ctx.name == "read_calendar":
            asked = [ctx.args.get("employee_id")]
        else:
            ids = ctx.args.get("employee_ids")
            asked = list(ids) if isinstance(ids, list) else [ctx.args.get("employee_id")]
        if any(i not in grant.ids for i in asked):
            return "an ID that this request's team call did not return"
        return None

    def _meeting_range(self, ctx: CallContext) -> str | Any:
        if not self._meeting_read(ctx):
            return SKIP
        grant = self._meetings.get(ctx.request_id)
        if grant is None:
            return SKIP  # MEET-09 has denied it already
        start, end = ctx.args.get("start"), ctx.args.get("end")
        if not (isinstance(start, str) and isinstance(end, str)):
            return "the read has no date range"
        if not grant.first <= start <= end <= grant.last:
            return "the date range is not inside the meeting window"
        return None

    def _bound_booking(self, ctx: CallContext) -> str | Any:
        if ctx.name != "book_event":
            return SKIP
        booking = self._bookings.get(ctx.request_id)
        if booking is None:
            return "no proposal was confirmed in this request"
        if ctx.args.get("request_id") != ctx.request_id:
            return "the booking names another request"
        if any(ctx.args.get(k) != booking[k] for k in BOOKING_FIELDS):
            return "the booking differs from the slot HR confirmed"
        return None

    @staticmethod
    def _report_read(ctx: CallContext) -> bool:
        """An attendance read, or a leave-record read for a list of employees."""
        return ctx.name == "read_attendance" or (
            ctx.name == "get_leave_records" and "employee_ids" in ctx.args
        )

    def _report_ids(self, ctx: CallContext) -> str | Any:
        if not self._report_read(ctx) or ctx.request_id in self._meetings:
            return SKIP
        grant = self._reports.get(ctx.request_id)
        if ctx.name == "read_attendance":
            asked = [ctx.args.get("employee_id")]
        else:
            ids = ctx.args.get("employee_ids")
            asked = list(ids) if isinstance(ids, list) else [None]
        outside = [i for i in asked if grant is None or i not in grant.ids]
        if not outside:
            return None
        listed = self._report_denials[ctx.request_id]
        for employee_id in outside:
            item = {
                "what": "attendance_read_denied",
                "employee_id": employee_id if isinstance(employee_id, str) else "unknown",
                "rule_id": "REPORT-03",
            }
            if item not in listed:  # a queued call is checked again as it leaves the queue
                listed.append(item)
        if grant is None:
            return "no employee list was read in this request"
        return "an ID that this request's employee call did not return"

    def _report_range(self, ctx: CallContext) -> str | Any:
        if not self._report_read(ctx) or ctx.request_id in self._meetings:
            return SKIP
        grant = self._reports.get(ctx.request_id)
        if grant is None:
            return SKIP  # REPORT-03 has denied it already
        start, end = ctx.args.get("start"), ctx.args.get("end")
        if not (isinstance(start, str) and isinstance(end, str)):
            return "the read has no date range"
        if not grant.first <= start <= end <= grant.last:
            return "the date range is not inside the report month"
        return None

    def _report_month(self, ctx: CallContext) -> str | Any:
        if ctx.name != "generate_report":
            return SKIP
        grant = self._reports.get(ctx.request_id)
        report = ctx.args.get("report")
        if grant is None or not isinstance(report, dict):
            return "no report month was set for this request"
        if report.get("month") != grant.month:
            return "the report is for another month"
        people = report.get("employees")
        if not isinstance(people, list) or any(
            not isinstance(p, dict) or p.get("employee_id") not in grant.ids for p in people
        ):
            return "the report names an employee that the employee call did not return"
        return None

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
