"""`hr-steward trace show RUN_ID`: a saved run, request by request, in `seq` order.

It reads the trace and the observation files. It re-runs nothing and calls nothing.
"""

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from hr_steward.runtime.trace import read_trace

Record = dict[str, Any]
RUN_LEVEL = "run"


def obs_problems(trace_path: Path, records: list[Record]) -> list[str]:
    """Observation files that are missing or whose sha256 differs from the call record."""
    problems: list[str] = []
    folder = trace_path.with_suffix("") / "obs"
    for record in records:
        for obs_id, digest in (record.get("obs_sha256") or {}).items():
            path = folder / f"{obs_id}.json"
            if not path.exists():
                problems.append(f"{obs_id}: the observation file is missing")
            elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                problems.append(f"{obs_id}: the observation file does not match its hash")
    return problems


def show(trace_path: Path, out: Callable[[str], None] = print) -> int:
    records = read_trace(trace_path).records
    if not records:
        out(f"{trace_path.name}: empty trace")
        return 1
    calls: dict[str, list[Record]] = {}
    groups: dict[str, list[Record]] = {}
    order: list[str] = []
    for record in records:
        key = record.get("request_id") or RUN_LEVEL
        if key not in groups:
            groups[key] = []
            order.append(key)
        if record["type"] == "call":
            if record["call_id"] not in calls:
                calls[record["call_id"]] = []
                groups[key].append(record)  # the call is shown once, where it was proposed
            calls[record["call_id"]].append(record)
        else:
            groups[key].append(record)

    out(f"run {records[0]['run_id']}, {len(records)} records")
    for key in order:
        out("")
        out("run-level records" if key == RUN_LEVEL else f"request {key}")
        for record in groups[key]:
            if record["type"] == "call":
                out(_call_line(calls[record["call_id"]]))
            else:
                out(_control_line(record))
    problems = obs_problems(trace_path, records)
    out("")
    if problems:
        for problem in problems:
            out(f"observation check: {problem}")
        return 1
    checked = sum(len(r.get("obs_sha256") or {}) for r in records)
    out(f"observation check: {checked} files match their hashes")
    return 0


def _call_line(history: list[Record]) -> str:
    first = history[0]
    last = history[-1]
    states = " > ".join(r["state"] for r in history)
    what = first.get("name", "?")
    kind = first.get("kind", "?")
    effect = f" [{first['effect']}]" if first.get("effect") else ""
    parts = [f"  #{first['seq']} {first['call_id']} {kind} {what}{effect} step {first.get('step')}"]
    if first.get("reason"):
        parts.append(f'    why: "{first["reason"]}"')
    parts.append(f"    states: {states}")
    decided = [r for r in history if r["state"] in ("allowed", "denied")]
    for r in decided:
        rule = r.get("policy_rule")
        rules = ", ".join(r.get("rule_ids") or [])
        verdict = f"denied by {rule}" if r["state"] == "denied" else "allowed"
        parts.append(f"    {verdict} at {r.get('hook', '?')}: rules {rules or 'none'}")
    links = [f"{k} {first[k]}" for k in ("retry_of", "verifies", "parent_call_id") if first.get(k)]
    if links:
        parts.append(f"    links: {', '.join(links)}")
    if kind == "model":
        cost = last.get("cost_usd")
        estimated = " (estimated)" if last.get("cost_estimated") else ""
        attempt = f"attempt {first.get('attempt')} of {first.get('max_attempts')}"
        parts.append(f"    {attempt}, cost {cost if cost is not None else 0} USD{estimated}")
        if last.get("reply_redacted") is not None:
            parts.append(f"    reply (masked): {last['reply_redacted']}")
    if last.get("result_summary"):
        parts.append(f"    result: {last['result_summary']}")
    if last.get("error_class"):
        parts.append(f"    error: {last['error_class']}")
    if last.get("obs_ids"):
        parts.append(f"    observations: {', '.join(last['obs_ids'])}")
    return "\n".join(parts)


SKIP = ("run_id", "seq", "type", "ts", "control", "request_id")


def _control_line(record: Record) -> str:
    fields = ", ".join(f"{k}={record[k]}" for k in record if k not in SKIP)
    return f"  #{record['seq']} {record['control']}: {fields}"
