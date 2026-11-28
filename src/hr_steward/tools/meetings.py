"""The local slot tool (MEET-03, MEET-06): `find_common_slot`, code with no HR system.

It goes through the dispatcher like every tool, so the busy intervals it was given and
the slots it found are in the trace. Working hours, the time zone, the weekend, company
holidays, the buffer, the grid and the slot limit come from the rules file. A value for
any of them in the call is ignored.
"""

import re
from datetime import date, time
from typing import Any
from zoneinfo import ZoneInfo

from hr_steward.meeting.slots import Hours, find_slots, meeting_days, parse_busy
from hr_steward.policy.arith import WEEKDAYS
from hr_steward.policy.rules import Rules
from hr_steward.runtime.tools import ToolError, ToolRegistry, ToolResult

EMPLOYEE_ID = re.compile(r"E\d{3}")
MAX_WINDOW_DAYS = 62


class MeetingTools:
    def __init__(self, rules: Rules) -> None:
        data = rules.data
        calendar = data.calendar
        self._zone = ZoneInfo(data.company.time_zone)
        self._hours = Hours(
            time.fromisoformat(calendar.working_hours.start),
            time.fromisoformat(calendar.working_hours.end),
            self._zone,
        )
        self._weekend = {WEEKDAYS.index(day) for day in calendar.weekend}
        self._holidays = {date.fromisoformat(h.date) for h in calendar.holidays}
        self._meetings = data.meetings

    def register(self, registry: ToolRegistry) -> None:
        registry.register_declared("find_common_slot", self.find_common_slot)

    async def find_common_slot(self, args: dict[str, Any]) -> ToolResult:
        try:
            first = date.fromisoformat(str(args["window_start"]))
            last = date.fromisoformat(str(args["window_end"]))
        except (KeyError, ValueError) as exc:
            raise ToolError("tool_error", "the window must be two ISO dates") from exc
        if not 0 <= (last - first).days < MAX_WINDOW_DAYS:
            raise ToolError("tool_error", "the window must run forward and stay within two months")
        members = args.get("members")
        if not isinstance(members, list) or not all(
            isinstance(m, str) and EMPLOYEE_ID.fullmatch(m) for m in members
        ):
            raise ToolError("tool_error", "the members must be a list of employee IDs")
        duration = args.get("duration_minutes")
        if isinstance(duration, bool) or not isinstance(duration, int):
            raise ToolError("tool_error", "the duration must be whole minutes")
        try:
            busy = {m: parse_busy((args.get("busy") or {}).get(m) or []) for m in members}
            absent = {
                m: {date.fromisoformat(str(d)) for d in days}
                for m, days in (args.get("absent") or {}).items()
            }
        except (TypeError, ValueError, KeyError, AttributeError) as exc:
            raise ToolError("tool_error", "the busy times or absent days cannot be read") from exc
        meetings = self._meetings
        result = find_slots(
            days=meeting_days(first, last, self._weekend, self._holidays),
            members=members,
            busy=busy,
            absent=absent,
            duration_minutes=duration,
            hours=self._hours,
            buffer_minutes=meetings.buffer_minutes,
            step_minutes=meetings.slot_step_minutes,
            limit=meetings.max_slots_proposed,
        )
        slots = [{"slot_id": f"s{n}", **slot.iso()} for n, slot in enumerate(result.slots, start=1)]
        return ToolResult(
            summary=f"{len(slots)} slots",
            data={
                "slots": slots,
                "absent": {m: [d.isoformat() for d in days] for m, days in result.absent.items()},
                "busy_days": [d.isoformat() for d in result.busy_days],
                "free_gaps": [gap.iso() for gap in result.free_gaps],
                "time_zone": str(self._zone),
            },
        )
