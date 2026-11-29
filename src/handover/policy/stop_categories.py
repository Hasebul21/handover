"""The stop category of a request that did not complete.

A request that ends in any outcome but `completed` carries exactly one category from the
fixed list in the rules file. Code picks it from the outcome, the cause and the rules the
request ended with. The model never picks it, and a completed request has none.
"""

from collections.abc import Iterable

from handover.policy.contract import STOP_CATEGORIES

CATEGORY_NAMES = STOP_CATEGORIES

OUTCOMES = ("completed", "declined", "escalated", "needs_info", "failed", "cancelled")
# A decline for a size or a format is a problem with the input, not a refusal by a rule.
INPUT_RULES = frozenset({"BUDGET-08", "INFO-07"})
# A run limit ended it: the breaker, a denial fuse, the queue wait or the queue room.
BUDGET_CAUSES = frozenset({"budget", "paused", "queue_expired", "queue_full", "budget_stop"})
INPUT_CAUSES = frozenset(
    {"unreadable", "schema_invalid", "invalid_json", "missing_field", "wrong_type", "not_text"}
)


def stop_category(outcome: str, cause: str | None, rule_ids: Iterable[str] | None) -> str | None:
    """The one category of a request that did not complete, or None when it completed."""
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown request outcome: {outcome}")
    rules = set(rule_ids or ())
    if outcome == "completed":
        return None
    if outcome == "needs_info":
        return "invalid_input"
    if outcome == "escalated":
        return "budget_exhausted" if cause in BUDGET_CAUSES else "needs_hr"
    if outcome == "declined":
        return "invalid_input" if rules & INPUT_RULES else "rule_denied"
    if outcome == "cancelled":
        return "budget_exhausted" if cause in BUDGET_CAUSES else "kill_switch"
    # failed
    if cause in BUDGET_CAUSES:
        return "budget_exhausted"
    if cause == "model_unavailable":
        return "model_unavailable"
    if cause in INPUT_CAUSES:
        return "invalid_input"
    return "system_failure"
