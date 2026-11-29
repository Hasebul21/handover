"""The daily agent-wide cap (DAILY-01).

One total for the whole agent for one day, on top of the per-request cap and the yearly
limits. It counts what the agent approved on its own, across every employee: fund approvals
(a count and a USD value) and leave approvals (a count). A request that would pass a limit is
not approved. It goes to HR as a case and changes nothing.

The totals live in the agent database, in `loop_marks`, one JSON row for each day
(`daily_effects:YYYY-MM-DD`). A request is counted once, by its request ID, after its write
was read back. The day comes from `handover.clock.today`, the one function that decides
"today", so the totals start again on the next day. This module never reads the clock.
"""

import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from handover import clock
from handover.agent.common import employee_of
from handover.agent.request import Identity, Outcome
from handover.agent.request import RequestContext as Ctx
from handover.policy.rules import Rules
from handover.state import AgentState

RULE = "DAILY-01"
CASE_TYPE = "daily_cap"
FEATURES = ("fund", "leave")
MARK = "daily_effects:"


@dataclass(frozen=True)
class Totals:
    count: int
    cents: int


def day_of(rules: Rules, at: datetime | None = None) -> date:
    """The day the totals are kept under: whatever `clock.today` says."""
    return clock.today(rules.data.clock, at=at)


class DailyCap:
    def __init__(self, state: AgentState, rules: Rules) -> None:
        self._state = state
        self._rules = rules

    @staticmethod
    def _name(day: date) -> str:
        return f"{MARK}{day.isoformat()}"

    def _load(self, day: date) -> dict[str, dict[str, int]]:
        rows = self._state.query("SELECT value FROM loop_marks WHERE name = ?", self._name(day))
        return json.loads(rows[0][0]) if rows else {}

    def totals(self, day: date, feature: str) -> Totals:
        entries = self._load(day).get(feature, {})
        return Totals(count=len(entries), cents=sum(int(v) for v in entries.values()))

    def limits(self, feature: str) -> tuple[int, int | None]:
        """The daily count and the daily value in cents (None for a feature with no value)."""
        section = getattr(self._rules.data.daily_cap, feature)
        usd = getattr(section, "max_usd", None)
        return section.max_count, None if usd is None else int(usd * 100)

    def over(self, day: date, feature: str, cents: int = 0) -> str | None:
        """`count` or `amount` when one more effect of this size would pass a daily limit,
        else None. The count is checked first."""
        max_count, max_cents = self.limits(feature)
        totals = self.totals(day, feature)
        if totals.count + 1 > max_count:
            return "count"
        if max_cents is not None and totals.cents + cents > max_cents:
            return "amount"
        return None

    def record(self, day: date, feature: str, request_id: str, cents: int = 0) -> None:
        """Count one approved effect. A request ID is counted once, so a resumed request that
        writes it again changes nothing."""
        data = self._load(day)
        entries = data.setdefault(feature, {})
        if request_id in entries:
            return
        entries[request_id] = int(cents)
        self._state.execute(
            "INSERT INTO loop_marks (name, value, ts) VALUES (?, ?, ?) "
            "ON CONFLICT (name) DO UPDATE SET value = excluded.value, ts = excluded.ts",
            self._name(day),
            json.dumps(data, sort_keys=True),
            clock.utc_now().isoformat(timespec="seconds"),
        )


async def escalate_over_cap(
    ctx: Ctx,
    identity: Identity,
    *,
    feature: str,
    route: str,
    limit: str,
    day: date,
    cents: int = 0,
    extra: dict[str, Any] | None = None,
) -> Outcome:
    """The request is not approved. A case goes to HR and the sender is told, in a fixed
    reply, that nothing has changed (DAILY-01)."""
    cap = DailyCap(ctx.claims.state, ctx.rules)
    totals = cap.totals(day, feature)
    max_count, max_cents = cap.limits(feature)
    detail: dict[str, Any] = {
        "reason": "daily_cap",
        "feature": feature,
        "limit": limit,
        "day": day.isoformat(),
        "approved_today": totals.count,
        "max_count": max_count,
        "changes_balance": False,
        **(extra or {}),
    }
    if max_cents is not None:
        detail.update(
            approved_today_usd=totals.cents / 100,
            max_usd=max_cents / 100,
            request_usd=cents / 100,
        )
    rules = [RULE]
    case = await ctx.save_case(
        purpose="escalation",
        case_type=CASE_TYPE,
        outcome="escalated",
        rule_ids=rules,
        route=route,
        identity=identity,
        writes_made=0,
        detail=detail,
    )
    assigned = (ctx.last_case or {}).get("assigned_to", []) if case else []
    ctx.dispatcher.record_control(
        "escalation",
        request_id=ctx.request_id,
        escalation_class=CASE_TYPE,
        requester=employee_of(identity),
        recipients=assigned,
        case_file=case,
        rule_ids=rules,
    )
    sent = await ctx.reply_phrase(identity, route, "passed_to_hr", RULE)
    return Outcome(
        "escalated",
        rules,
        reply_sent=sent,
        case_file=case,
        employee_id=employee_of(identity),
        fields={"case_type": CASE_TYPE, "daily_limit": limit, "write": "not_attempted"},
    )
