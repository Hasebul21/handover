"""The live terminal monitor. It tails a run's trace and prints one line per record.

It reads only the trace the dispatcher writes, so the live view and the audit trail never
disagree. It calls no model and no tool. Each line shows the request and step, the tool or
model, its state and short reason, the policy decision with its rule ID, the cost so far
against the cap, the retry attempt, the breaker state, the items waiting, and a
`STOP REQUESTED` line once a stop is made. The print time minus the record's `ts` is kept
for each line, so T-11 can check the lag.
"""

import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.markup import escape

from handover import clock
from handover.runtime.rule_hits import record_rules, top_rules

DECISION_STATES = ("allowed", "denied")
FINAL = ("completed", "failed", "denied", "cancelled", "unknown")


@dataclass
class MonitorState:
    """What the monitor has seen so far in one trace."""

    cost_usd: float = 0.0
    cap_usd: float | None = None
    breaker: str = "closed"
    stop_requested: bool = False
    paused: str | None = None
    waiting: set[str] = field(default_factory=set)
    counts: dict[str, int] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    steps: dict[str, Any] = field(default_factory=dict)
    hits: dict[str, int] = field(default_factory=dict)


def _cost(state: MonitorState) -> str:
    cap = f"{state.cap_usd:g}" if state.cap_usd is not None else "?"
    return f"cost {state.cost_usd:.6f}/{cap} USD"


def _top_rules(state: MonitorState) -> str:
    """The five rules with the most hits so far, or nothing before any rule has fired."""
    top = top_rules(state.hits)
    if not top:
        return ""
    return " | top rules " + ", ".join(f"{t['rule_id']} x{t['hits']}" for t in top)


def _tail(state: MonitorState) -> str:
    waiting = f"waiting {len(state.waiting)}"
    return f"{_cost(state)} | breaker {state.breaker} | {waiting}"


def format_record(state: MonitorState, record: dict[str, Any]) -> str | None:
    """Update the state with one record and return its line, or None for no line.
    The line is plain text with rich markup; record values are escaped."""
    seq = record.get("seq")
    for rule_id in record_rules(record):
        state.hits[rule_id] = state.hits.get(rule_id, 0) + 1
    if record.get("type") == "control":
        return _control_line(state, record, seq)
    if record.get("type") != "call":
        return None
    call_id = str(record.get("call_id"))
    status = str(record.get("state"))
    if status == "proposed":
        state.names[call_id] = str(record.get("name") or record.get("kind"))
        state.steps[call_id] = record.get("step")
    if status == "queued":
        state.waiting.add(call_id)
    elif status != "allowed":
        state.waiting.discard(call_id)
    if status in FINAL:
        state.counts[status] = state.counts.get(status, 0) + 1
    cost = record.get("cost_usd")
    if status in FINAL and isinstance(cost, int | float):
        state.cost_usd += float(cost)
    parts = [
        f"#{seq}",
        escape(str(record.get("request_id") or "-")),
        f"step {state.steps.get(call_id, '?')}",
        escape(state.names.get(call_id, "?")),
        call_id,
        _state_markup(status),
    ]
    if status in DECISION_STATES or record.get("policy_rule"):
        rule = record.get("policy_rule")
        rules = record.get("rule_ids") or []
        if status == "denied" or rule:
            parts.append(f"[bold red]rule {escape(str(rule))}[/]")
        elif rules:
            parts.append(f"rules {escape(', '.join(map(str, rules)))}")
    attempt = record.get("attempt")
    if attempt and record.get("max_attempts"):
        parts.append(f"attempt {attempt} of {record['max_attempts']}")
    if record.get("error_class"):
        parts.append(f"error {escape(str(record['error_class']))}")
    text = record.get("reason") or record.get("result_summary")
    if text:
        parts.append(f'"{escape(str(text)[:80])}"')
    return "  ".join(parts) + f"  | {_tail(state)}"


def _state_markup(status: str) -> str:
    colour = {
        "denied": "bold red",
        "failed": "red",
        "cancelled": "yellow",
        "unknown": "magenta",
        "completed": "green",
        "cancel_requested": "yellow",
    }.get(status)
    return f"[{colour}]{status}[/]" if colour else status


def _control_line(state: MonitorState, record: dict[str, Any], seq: Any) -> str | None:
    control = record.get("control")
    if control == "arming":
        budgets = record.get("budgets") or {}
        cap = budgets.get("cost_cap_usd")
        state.cap_usd = float(cap) if isinstance(cap, int | float) else None
        run_id = escape(str(record.get("run_id")))
        return f"#{seq} run {run_id} armed, model {record.get('model_impl')}  | {_tail(state)}"
    if control == "previous_run":
        from handover.runtime.previous_run import previous_run_line

        return f"#{seq} [bold]{escape(previous_run_line(record))}[/]  | {_tail(state)}"
    if control == "stop_requested":
        state.stop_requested = True
        return (
            f"#{seq} [bold white on red] STOP REQUESTED [/] by {escape(str(record.get('source')))},"
            f" active {len(record.get('active_call_ids') or [])},"
            f" queued {len(record.get('queued_call_ids') or [])}  | {_tail(state)}"
        )
    if control == "stop_acknowledged":
        return f"#{seq} stop acknowledged in {record.get('latency_ms')} ms  | {_tail(state)}"
    if control == "switch_flipped":
        size, name = escape(str(record.get("size"))), escape(str(record.get("name")))
        rules = ", ".join(record.get("rule_ids") or [])
        return (
            f"#{seq} [bold white on red] SWITCH [/] {size} {name} {record.get('state')},"
            f" active {len(record.get('active_call_ids') or [])},"
            f" queued {len(record.get('queued_call_ids') or [])}"
            f"{' rule ' + escape(rules) if rules else ''}  | {_tail(state)}"
        )
    if control == "switch_acknowledged":
        return (
            f"#{seq} switch {escape(str(record.get('size')))} {escape(str(record.get('name')))}"
            f" stopped {record.get('stopped_calls')} calls,"
            f" switch_latency_ms {record.get('switch_latency_ms')}  | {_tail(state)}"
        )
    if control == "circuit_breaker":
        state.breaker = str(record.get("state"))
        return f"#{seq} [bold red]circuit breaker {escape(state.breaker)}[/]  | {_tail(state)}"
    if control == "run_paused":
        state.paused = ", ".join(record.get("rule_ids") or [])
        return f"#{seq} [bold red]RUN PAUSED[/] rule {escape(state.paused)}  | {_tail(state)}"
    if control == "route":
        return (
            f"#{seq} {escape(str(record.get('request_id')))}"
            f" route {escape(str(record.get('route')))}"
            f" by {escape(str(record.get('decided_by')))}"
            f" rules {escape(', '.join(record.get('rule_ids') or []))}  | {_tail(state)}"
        )
    if control in ("request_start", "request_end", "hand_over", "escalation", "case_saved"):
        extra = ""
        if control == "request_end":
            extra = f" {record.get('outcome')}"
            if record.get("cause"):
                extra += f" ({escape(str(record['cause']))})"
        rules = record.get("rule_ids") or []
        if rules:
            extra += f" rules {escape(', '.join(rules))}"
        return f"#{seq} {escape(str(record.get('request_id')))} {control}{extra}  | {_tail(state)}"
    if control == "run_summary":
        per_request = record.get("cost_per_request_usd")
        cost = (
            f" | cost per request {per_request:.6f} USD"
            if isinstance(per_request, int | float)
            else ""
        )
        return (
            f"#{seq} run ended {record.get('outcome')}{_top_rules(state)}{cost}  | {_tail(state)}"
        )
    return None


def _finished(path: Path) -> bool:
    """True when the trace's last complete line is the run summary."""
    data = path.read_bytes()
    end = data.rstrip(b"\n").rfind(b"\n") + 1
    return b'"control":"run_summary"' in data[end:]


def live_trace(
    traces: Path,
    *,
    poll_s: float = 0.2,
    timeout_s: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Path | None:
    """The newest run in `traces` that has not finished, or the next one to start. A run
    that starts after this call is followed even if it ends before the next poll."""
    began = clock()
    before = set(traces.glob("run-*.jsonl")) if traces.is_dir() else set()
    while True:
        if traces.is_dir():
            runs = sorted(traces.glob("run-*.jsonl"))
            fresh = [p for p in runs if p not in before or not _finished(p)]
            if fresh:
                return fresh[-1]
        if timeout_s is not None and clock() - began > timeout_s:
            return None
        time.sleep(poll_s)


def parse_ts(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def follow(
    path: Path,
    *,
    poll_s: float = 0.1,
    stop_after_summary: bool = True,
    timeout_s: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[dict[str, Any]]:
    """Yield each complete record as it is appended. A torn last line waits for its end."""
    began = clock()
    while not path.exists():
        if timeout_s is not None and clock() - began > timeout_s:
            return
        time.sleep(poll_s)
    buffer = b""
    with path.open("rb") as handle:
        while True:
            chunk = handle.read()
            if chunk:
                buffer += chunk
                *lines, buffer = buffer.split(b"\n")
                for line in lines:
                    if not line.strip():
                        continue
                    record = json.loads(line)
                    yield record
                    if stop_after_summary and record.get("control") == "run_summary":
                        return
                continue
            if timeout_s is not None and clock() - began > timeout_s:
                return
            time.sleep(poll_s)


@dataclass(frozen=True)
class Printed:
    seq: int
    line: str
    lag_ms: int


def monitor(
    path: Path,
    *,
    console: Console | None = None,
    poll_s: float = 0.1,
    timeout_s: float | None = None,
    on_line: Callable[[Printed], None] | None = None,
) -> MonitorState:
    """Print one line per record until the run summary, or until `timeout_s`."""
    console = console or Console(highlight=False, soft_wrap=True)
    state = MonitorState()

    def emit(record: dict[str, Any], line: str) -> None:
        console.print(line)
        printed_at = clock.utc_now()
        lag = round((printed_at - parse_ts(str(record["ts"]))).total_seconds() * 1000)
        if on_line is not None:
            on_line(Printed(int(record["seq"]), line, lag))

    # The `previous_run` line comes first: the arming line waits for the next record, and
    # follows it when that record is `previous_run`.
    held: tuple[dict[str, Any], str] | None = None
    for record in follow(path, poll_s=poll_s, timeout_s=timeout_s):
        line = format_record(state, record)
        if line is None:
            continue
        if record.get("control") == "arming" and held is None:
            held = (record, line)
            continue
        if held is not None:
            if record.get("control") == "previous_run":
                emit(record, line)
                emit(*held)
                held = None
                continue
            emit(*held)
            held = None
        emit(record, line)
    if held is not None:
        emit(*held)
    return state
