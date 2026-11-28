"""The run summary, computed from the trace records alone.

`Run.finish()` and crash recovery both use this one function, so a recovered summary and a
normal one count the same way.
"""

from collections import Counter
from datetime import datetime
from typing import Any

from handover.runtime.lifecycle import FINAL_STATES
from handover.runtime.rule_hits import count_rule_hits, top_rules

RUN_OUTCOMES = ("completed", "escalated", "stopped", "failed")
PREVIOUS_RUN_FIELDS = (
    "previous_run_id",
    "previous_outcome",
    "recovered_unknown_calls",
    "unknown_calls",
    "emails_unprocessed",
    "open_claims",
)
FINAL = {s.value for s in FINAL_STATES}


def parse_ts(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def summarize(
    records: list[dict[str, Any]],
    *,
    outcome: str,
    ended_at: datetime,
    cause: str | None = None,
    rule_ids: list[str] | None = None,
    stop_latency_ms: int | None = None,
    recovered: bool = False,
) -> dict[str, Any]:
    if outcome not in RUN_OUTCOMES:
        raise ValueError(f"unknown run outcome: {outcome}")
    calls = [r for r in records if r["type"] == "call"]
    controls = [r for r in records if r["type"] == "control"]

    final_state: dict[str, str] = {}
    proposed: dict[str, dict[str, Any]] = {}
    started: set[str] = set()
    for r in calls:
        if r["state"] == "proposed":
            proposed[r["call_id"]] = r
        if r["state"] == "started":
            started.add(r["call_id"])
        if r["state"] in FINAL:
            final_state[r["call_id"]] = r["state"]

    model_ids = {c for c, r in proposed.items() if r.get("kind") == "model"}
    model_finals = [
        r for r in calls if r["call_id"] in model_ids and r["state"] in FINAL and "cost_usd" in r
    ]
    denials = Counter(r["policy_rule"] for r in calls if r["state"] == "denied")
    arming = next((r for r in controls if r["control"] == "arming"), None)
    if arming is not None:
        begun = parse_ts(arming["ts"])
    else:
        begun = parse_ts(records[0]["ts"]) if records else ended_at

    cost_by_request: dict[str, float] = {}
    for r in model_finals:
        request_id = r.get("request_id")
        if request_id:
            cost_by_request[request_id] = cost_by_request.get(request_id, 0.0) + r["cost_usd"]
    handled = sum(1 for r in controls if r["control"] == "request_end")
    hits = count_rule_hits(records)
    previous = next((r for r in controls if r["control"] == "previous_run"), None)
    summary: dict[str, Any] = {
        "outcome": outcome,
        "cause": cause,
        "rule_ids": rule_ids,
        "duration_ms": max(0, round((ended_at - begun).total_seconds() * 1000)),
        "requests_by_outcome": dict(
            Counter(r["outcome"] for r in controls if r["control"] == "request_end")
        ),
        "calls_by_state": dict(Counter(final_state.values())),
        "model_calls": len(model_ids),
        "retries": sum(1 for r in proposed.values() if r.get("retry_of")),
        "denials_by_rule": dict(denials),
        "rule_hits": hits,
        "top_rules": top_rules(hits),
        "injection_suspected": sum(1 for r in controls if r["control"] == "injection_suspected"),
        "cost_usd": round(sum(r["cost_usd"] for r in model_finals), 6),
        # The cost of each request that made a model call, and the model cost of the run
        # divided by the requests it handled. None when it handled none.
        "cost_by_request": {k: round(v, 6) for k, v in cost_by_request.items()},
        "cost_per_request_usd": (
            round(sum(r["cost_usd"] for r in model_finals) / handled, 6) if handled else None
        ),
        "cost_estimated_usd": round(
            sum(r["cost_usd"] for r in model_finals if r.get("cost_estimated")), 6
        ),
        "stop_latency_ms": stop_latency_ms,
        # Every kill switch flip that stopped calls, at each size, with its measured latency.
        "switch_latencies": [
            {
                "size": r.get("size", "global"),
                "name": r.get("name"),
                "switch_latency_ms": r["switch_latency_ms"],
            }
            for r in controls
            if r["control"] in ("switch_acknowledged", "stop_acknowledged")
            and "switch_latency_ms" in r
        ],
        "started_calls": len(started),
        "breaker_opened": any(r["control"] == "circuit_breaker" for r in controls),
        "rules_hash": arming.get("rules_hash") if arming else None,
        "recovered": recovered,
        "previous_run": (
            {k: previous.get(k) for k in PREVIOUS_RUN_FIELDS} if previous is not None else None
        ),
    }
    return summary
