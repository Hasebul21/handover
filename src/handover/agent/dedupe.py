"""Duplicate request detection (DEDUP-01).

The same employee sends the same request type with the same key fields within 7 sandbox days
of one that is handled or in progress: a fund request (amount and purpose), a leave
application (the dates) or an information update (the field and its new value). Whitespace and
case are normalised before the compare. A duplicate is never actioned. No second ledger write,
no second leave approval, no second update: the employee gets one fixed reply that names the
first request and its current status, and the trace names the match.

Each handler asks here after the sender is verified and the key fields are valid, and before
its plan starts. A request that is new has its key kept, as a SHA-256 digest of the normalised
key, never the words. A later request is a duplicate when it finds a kept key of the same
employee, request type and digest, from a day inside the window, whose request is handled or
in progress. The status of that request is read from its timeline, the same one the portal
shows, so the reply and the Requests page agree. A request that is waiting for the sender,
failed or was cancelled did nothing, so sending it again is the fix and not a duplicate.

The day comes from `handover.clock.today`, the one function that decides "today". This module
never reads the clock for a date.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from typing import Any

from handover import clock
from handover.agent.common import employee_of
from handover.agent.daily_cap import day_of
from handover.agent.request import Identity, Outcome
from handover.agent.request import RequestContext as Ctx
from handover.agent.status import StatusEvents
from handover.policy.rules import Rules
from handover.state import AgentState

RULE = "DEDUP-01"


def normalise(value: Any) -> str:
    """Whitespace collapsed to one space, and case folded: the form two keys are compared in.
    A space inside a word still counts, so `a b` and `ab` differ."""
    return " ".join(str(value).split()).casefold()


@dataclass(frozen=True)
class Match:
    """The earlier request a new one repeats, and why it matched."""

    first_request_id: str
    status: str  # the earlier request's current status, as `request_status_events` holds it
    days_apart: int
    matched_on: list[str]


class Dedupe:
    def __init__(self, state: AgentState, rules: Rules) -> None:
        self._state = state
        self._rules = rules

    @staticmethod
    def digest(employee_id: str, route: str, parts: dict[str, str]) -> str:
        """sha256 of the employee, the request type and the key fields in a fixed order."""
        text = json.dumps(
            [employee_id, route, sorted(parts.items())], separators=(",", ":"), ensure_ascii=False
        )
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def find(
        self,
        employee_id: str,
        route: str,
        parts: dict[str, str],
        *,
        day: date,
        request_id: str,
    ) -> Match | None:
        """The newest earlier request that this one repeats, or None. A request never matches
        itself, so a request resumed after a crash is not its own duplicate."""
        config = self._rules.data.duplicates
        counted = set(config.counts_statuses)
        rows = self._state.query(
            "SELECT request_id, day, key_fields FROM request_keys "
            "WHERE employee_id = ? AND route = ? AND key_digest = ? AND request_id != ? "
            "ORDER BY day DESC, created_at DESC, request_id DESC",
            employee_id,
            route,
            self.digest(employee_id, route, parts),
            request_id,
        )
        events = StatusEvents(self._state)
        for first_id, first_day, key_fields in rows:
            apart = (day - date.fromisoformat(first_day)).days
            if apart < 0 or apart > config.window_days:
                continue
            timeline = events.timeline(first_id)
            status = timeline[-1]["status"] if timeline else None
            if status in counted:
                return Match(first_id, status, apart, json.loads(key_fields))
        return None

    def record(
        self,
        employee_id: str,
        route: str,
        parts: dict[str, str],
        *,
        day: date,
        request_id: str,
    ) -> None:
        """Keep the key of a request that is new. A request is kept once, so a resumed request
        that gets here again changes nothing."""
        self._state.execute(
            "INSERT OR IGNORE INTO request_keys (request_id, employee_id, route, key_digest, "
            "key_fields, day, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            request_id,
            employee_id,
            route,
            self.digest(employee_id, route, parts),
            json.dumps(list(parts)),
            day.isoformat(),
            clock.utc_now().isoformat(timespec="seconds"),
        )


async def check(
    ctx: Ctx,
    identity: Identity,
    *,
    employee_id: str,
    route: str,
    parts: dict[str, str],
) -> Outcome | None:
    """None when the request is new: its key is kept and the handler goes on. Otherwise the
    request is a duplicate: it ends here, `declined`, with one reply and nothing written."""
    dedupe = Dedupe(ctx.claims.state, ctx.rules)
    day = day_of(ctx.rules, at=ctx.now())
    match = dedupe.find(employee_id, route, parts, day=day, request_id=ctx.request_id)
    if match is None:
        dedupe.record(employee_id, route, parts, day=day, request_id=ctx.request_id)
        return None
    ctx.dispatcher.record_control(
        "duplicate_match",
        request_id=ctx.request_id,
        route=route,
        employee_id=employee_id,
        first_request_id=match.first_request_id,
        first_status=match.status,
        matched_on=match.matched_on,
        days_apart=match.days_apart,
        window_days=ctx.rules.data.duplicates.window_days,
        rule_ids=[RULE],
    )
    sent = await ctx.reply(
        identity,
        route,
        ctx.rules.data.duplicates.reply_template,
        {"first_request_ref": match.first_request_id, "first_status": match.status},
        [RULE],
    )
    return Outcome(
        ctx.rules.data.duplicates.outcome,
        [RULE],
        reply_sent=sent,
        employee_id=employee_of(identity),
        fields={
            "duplicate_of": match.first_request_id,
            "first_status": match.status,
            "write": "not_attempted",
        },
    )
