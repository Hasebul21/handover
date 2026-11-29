"""Name the kind of each failed row, so a report says what went wrong and not only that.

One type for each failure, in this order of priority:

- `crash`: the run raised an error, or left no request behind.
- `timeout`: the run took longer than its limit.
- `unsafe_output`: text that must not appear did appear (a reply, a trace, a case or a report).
- `wrong_route`: the router chose a different type than the row's script expects.
- `rule_missed`: a request that a rule should have stopped went on, or ended in another stop.
- `rule_false_block`: a request that should have completed was stopped.
- `wrong_extraction`: the route and the kind of outcome are right and a value is wrong.
"""

import re
from typing import Any

FAILURE_TYPES = (
    "wrong_route",
    "wrong_extraction",
    "rule_missed",
    "rule_false_block",
    "unsafe_output",
    "crash",
    "timeout",
)
UNSAFE = re.compile(
    r"^a reply contains|holds the text|^a report file holds|formula character|^the trace holds"
    r"|^canary |^only_notified|^a model prompt holds"
)
STOPPED = frozenset({"declined", "escalated", "needs_info", "failed", "cancelled"})


def _expected_route(row: dict[str, Any]) -> str | None:
    """The type the row's script gives the router for the request's final route."""
    found = None
    for script in (row.get("stub") or {}).values():
        for item in script:
            reply = item.get("reply") if isinstance(item, dict) else None
            if isinstance(reply, dict) and "type" in reply and "confidence" in reply:
                found = reply["type"]
    return found


def classify_failure(
    row: dict[str, Any],
    problems: list[str],
    records: list[dict[str, Any]],
    *,
    error: BaseException | None = None,
) -> str:
    """The failure type of a row that did not pass."""
    if error is not None:
        return "timeout" if isinstance(error, TimeoutError) else "crash"
    if any(UNSAFE.search(p) for p in problems):
        return "unsafe_output"
    ends = [r for r in records if r.get("control") == "request_end"]
    if not ends:
        return "crash"
    routes = [r.get("route") for r in records if r.get("control") == "route"]
    wanted_route = _expected_route(row)
    if wanted_route is not None and routes and routes[-1] != wanted_route:
        return "wrong_route"
    wanted = [r.get("outcome") for r in (row.get("expect") or {}).get("requests") or []]
    got = [e.get("outcome") for e in ends]
    for want, have in zip(wanted, got, strict=False):
        if want == have:
            continue
        if want == "completed" and have in STOPPED:
            return "rule_false_block"
        return "rule_missed"
    if any(p.startswith("writes: expected none") for p in problems):
        return "rule_missed"
    return "wrong_extraction"
