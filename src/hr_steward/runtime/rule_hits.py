"""How often each rule fired in a run, counted from the trace records alone.

A hit is one trace record that names the rule in `rule_ids`. A rule named twice in one
record counts once. The `arming` and `run_summary` records are left out, and so is
`notice_sent`, which only repeats the rules of the request it belongs to. The run summary, crash
recovery and the monitor all use these functions, so they count the same way.
"""

from collections import Counter
from collections.abc import Iterable
from typing import Any

TOP_RULES = 5
NOT_COUNTED = frozenset({"arming", "run_summary", "notice_sent"})


def counts_as_hit(record: dict[str, Any]) -> bool:
    """True when the record's `rule_ids` are decisions and not a repeat or a header."""
    if record.get("type") == "control":
        return record.get("control") not in NOT_COUNTED
    return record.get("type") == "call"


def record_rules(record: dict[str, Any]) -> list[str]:
    """The distinct rules this record hits, in the order the record lists them."""
    if not counts_as_hit(record):
        return []
    return list(dict.fromkeys(record.get("rule_ids") or []))


def count_rule_hits(records: Iterable[dict[str, Any]]) -> dict[str, int]:
    hits: Counter[str] = Counter()
    for record in records:
        hits.update(record_rules(record))
    return dict(sorted(hits.items()))


def top_rules(hits: dict[str, int], limit: int = TOP_RULES) -> list[dict[str, Any]]:
    """The rules with the most hits: highest first, ties by rule ID."""
    ranked = sorted(hits.items(), key=lambda item: (-item[1], item[0]))
    return [{"rule_id": rule_id, "hits": count} for rule_id, count in ranked[:limit]]
