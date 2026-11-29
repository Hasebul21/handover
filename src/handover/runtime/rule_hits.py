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
# `rule_fired` names the rules a reply may cite. It repeats the decision of the request it
# belongs to, so the run's hit counts leave it out, like `notice_sent`.
RULE_FIRED = "rule_fired"
NOT_COUNTED = frozenset({"arming", "run_summary", "notice_sent", RULE_FIRED})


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


def fired_in_record(record: dict[str, Any]) -> list[str]:
    """The rules this record shows as fired for its request: its counted hits, and the rules
    of a `rule_fired` record. A reply may name these and no others."""
    if record.get("type") == "control" and record.get("control") == RULE_FIRED:
        return list(dict.fromkeys(record.get("rule_ids") or []))
    return record_rules(record)


def request_fired_rules(records: Iterable[dict[str, Any]], request_id: str) -> set[str]:
    """Every rule the trace shows as fired for one request."""
    fired: set[str] = set()
    for record in records:
        if record.get("request_id") == request_id:
            fired.update(fired_in_record(record))
    return fired
