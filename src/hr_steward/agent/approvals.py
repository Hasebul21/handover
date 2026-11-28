"""Approval binding: an HR approval covers exactly one action.

An action is a tool, its arguments, the employee it is for and the request that raised
it. Its digest is the SHA-256 of those four as canonical JSON (sorted keys, no spaces), so
any change to any of them gives another digest. The digest is saved with the approval and
written to the trace. Before the approved action runs, code builds it again from fresh
reads, and a different digest means the approval does not cover it.
"""

import hashlib
import json
from typing import Any

BOOKING_TOOL = "book_event"


def action_digest(
    *, tool: str, arguments: dict[str, Any], employee_id: str, request_id: str
) -> str:
    action = {
        "tool": tool,
        "arguments": arguments,
        "employee_id": employee_id,
        "request_id": request_id,
    }
    text = json.dumps(action, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def booking_action(
    proposal_id: str, slot: dict[str, Any], attendees: list[str]
) -> tuple[str, dict[str, Any]]:
    """The booking one slot stands for, as `book_event` is called with it. The booking
    request's own ID is left out: the approval binds the request that raised it."""
    return BOOKING_TOOL, {
        "booking_key": f"{proposal_id}:{slot['slot_id']}",
        "members": list(attendees),
        "start_at": slot["start"],
        "end_at": slot["end"],
    }


def booking_digest(
    proposal_id: str,
    slot: dict[str, Any],
    attendees: list[str],
    *,
    employee_id: str,
    request_id: str,
) -> str:
    tool, arguments = booking_action(proposal_id, slot, attendees)
    return action_digest(
        tool=tool, arguments=arguments, employee_id=employee_id, request_id=request_id
    )
