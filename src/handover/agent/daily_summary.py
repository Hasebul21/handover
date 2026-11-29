"""The daily summary to HR: one notice a day, built by code from the saved traces.

For one sandbox day it lists the requests the agent handled on its own, by kind; the requests
it escalated, and to whom; the requests it denied, each with its rule IDs; the nightly
reconciliation's findings; the runs the kill switch stopped; and the requests that did not
finish. Each line names its request or run and its trace file, `traces/RUN_ID.jsonl`.

- **From the traces only.** A run belongs to the day its `arming` record names in
  `clock_today`, the project clock (`handover.clock`, with `data/clock.yaml` when the sandbox
  date was moved). No model is asked, and the same traces give the same text. A request that
  ran in two runs, such as one resumed after a stop, counts once, with its last outcome.
- **Sent once a day.** The agent database keeps one row in `loop_marks` for each day sent
  (`daily_summary:YYYY-MM-DD`): `sending` before the notice and `sent` after it. A second call
  for a day already sent sends nothing. A send a crash cut short resumes with the same request
  ID, so the outbox finds the notice it already wrote and writes no second one.
- **Sent like any other notice.** The send is a request of its own on the channel below, with
  a `send_message` call, its read-back and `notice_sent`, through the same hooks as a reply.

The loop's own work is left out of the request lists: the reconciliation has its section, and
the summary and the case reminders are not requests that people made.
"""

import json
import sqlite3
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from handover import clock
from handover.agent.reconcile import UNITS
from handover.agent.reconcile_store import CHANNEL as RECONCILE_CHANNEL
from handover.agent.reminders import CHANNEL as REMINDER_CHANNEL
from handover.agent.templates import Rendered, render
from handover.policy.rules import Rules
from handover.runtime.trace import TraceCorruptError, read_trace
from handover.state import AgentState

CHANNEL = "schedule:daily_summary"
TEMPLATE = "TPL-20"
PURPOSE = "summary"
MARK = "daily_summary:"
SEEN = "daily_summary:day_seen"
TRACE_FILES = "run-*.jsonl"
CASES = "outputs/cases"
SECTIONS = (
    "handled_list",
    "escalated_list",
    "denied_list",
    "reconcile_list",
    "stopped_list",
    "unfinished_list",
)
# Requests the loop makes for itself. They are not counted as requests that people made.
NOT_REQUESTS = frozenset({CHANNEL, RECONCILE_CHANNEL, REMINDER_CHANNEL})


@dataclass
class DaySummary:
    day: str
    runs: list[str] = field(default_factory=list)
    handled: dict[str, list[str]] = field(default_factory=dict)  # kind -> request entries
    escalated: list[str] = field(default_factory=list)
    denied: list[str] = field(default_factory=list)
    reconcile: list[str] = field(default_factory=list)
    stopped: list[str] = field(default_factory=list)
    unfinished: list[str] = field(default_factory=list)

    def slots(self) -> dict[str, list[str]]:
        handled = [
            f"{kind} ({len(entries)}): {'; '.join(entries)}"
            for kind, entries in sorted(self.handled.items())
        ]
        return {
            "handled_list": handled,
            "escalated_list": list(self.escalated),
            "denied_list": list(self.denied),
            "reconcile_list": list(self.reconcile),
            "stopped_list": list(self.stopped),
            "unfinished_list": list(self.unfinished),
        }

    def counts(self) -> dict[str, int]:
        return {
            "handled": sum(len(v) for v in self.handled.values()),
            "escalated": len(self.escalated),
            "denied": len(self.denied),
            "reconcile_lines": len(self.reconcile),
            "stopped_runs": len(self.stopped),
            "unfinished": len(self.unfinished),
        }


def hr_labels(rules: Rules) -> dict[str, str]:
    """Plain names for the people a case can go to: the HR users, then the approver pool."""
    labels = {u.employee_id: u.label for u in rules.data.hr_users.users}
    roles = rules.data.templates.slot_types["recipient_role"].labels or {}
    for member in rules.data.approvers.pool:
        labels.setdefault(member.employee_id, roles.get(member.role, member.role))
    return labels


def collect(
    traces: Path,
    day: str,
    *,
    labels: Mapping[str, str] | None = None,
    exclude_runs: Collection[str] = (),
) -> DaySummary:
    """Read every saved trace whose run is on `day` and sort what happened into sections.

    Traces are read in file-name order, which is run order, so the result never depends on
    when a file was written or touched. A trace that cannot be read is named, not skipped."""
    labels = labels or {}
    summary = DaySummary(day)
    starts: dict[str, dict[str, Any]] = {}
    ends: dict[str, tuple[dict[str, Any], dict[str, Any], str]] = {}
    sent_to: dict[str, dict[str, Any]] = {}
    unreadable: list[str] = []
    for path in sorted(Path(traces).glob(TRACE_FILES)):
        run_id = path.stem
        if run_id in exclude_runs:
            continue
        try:
            records = read_trace(path).records
        except (OSError, TraceCorruptError):
            unreadable.append(run_id)
            continue
        arming = next((r for r in records if r.get("control") == "arming"), None)
        if arming is None or arming.get("clock_today") != day:
            continue
        summary.runs.append(run_id)
        trace = f"traces/{path.name}"
        _read_run(summary, run_id, trace, records, starts, ends, sent_to)
    for request_id in sorted(ends):
        end, start, trace = ends[request_id]
        if start.get("channel") in NOT_REQUESTS:
            continue
        _sort_request(summary, request_id, end, start, trace, sent_to.get(request_id), labels)
    summary.unfinished += [f"{run_id}: trace could not be read" for run_id in unreadable]
    return summary


def _read_run(
    summary: DaySummary,
    run_id: str,
    trace: str,
    records: list[dict[str, Any]],
    starts: dict[str, dict[str, Any]],
    ends: dict[str, tuple[dict[str, Any], dict[str, Any], str]],
    sent_to: dict[str, dict[str, Any]],
) -> None:
    findings: dict[str, list[str]] = {}
    checks: list[dict[str, Any]] = []
    stop: dict[str, Any] = {}
    for record in records:
        control = record.get("control")
        request_id = record.get("request_id")
        if control == "request_start":
            starts[request_id] = record
        elif control == "request_end":
            ends[request_id] = (record, starts.get(request_id, {}), trace)  # the last one wins
        elif control == "escalation":
            sent_to[request_id] = record
        elif control == "case_saved" and record.get("outcome") == "escalated":
            sent_to.setdefault(request_id, record)
        elif control == "reconcile_done":
            checks.append(record)
        elif control in ("reconcile_case_opened", "reconcile_case_extended"):
            findings.setdefault(request_id, []).append(_finding(record, trace))
        elif control == "stop_requested":
            stop["source"] = record.get("source")
        elif control == "stop_acknowledged":
            stop["latency_ms"] = record.get("latency_ms")
        elif control == "run_summary" and record.get("outcome") == "stopped":
            stop.setdefault("latency_ms", record.get("stop_latency_ms"))
            stop["stopped"] = True
    for check in checks:
        summary.reconcile.append(_check_line(check, trace))
        summary.reconcile += findings.pop(check.get("request_id"), [])
    for lines in findings.values():  # a check a crash cut short still shows what it found
        summary.reconcile += lines
    if stop.get("stopped"):
        line = f"{run_id} stopped by {stop.get('source') or 'a stop'}"
        if stop.get("latency_ms") is not None:
            line += f", acknowledged in {stop['latency_ms']} ms"
        summary.stopped.append(f"{line}, in {trace}")


def _check_line(check: dict[str, Any], trace: str) -> str:
    total = int(check.get("fund_checked") or 0) + int(check.get("leave_checked") or 0)
    mismatches = int(check.get("mismatches") or 0)
    line = f"{check.get('day')}: {total} checks"
    if mismatches == 0:
        line += ", all matched"
    else:
        line += f", {mismatches} mismatch" + ("" if mismatches == 1 else "es")
        if check.get("paused"):
            line += f", paused {', '.join(check['paused'])}"
    return f"{line}, {check.get('request_id')} in {trace}"


def _finding(record: dict[str, Any], trace: str) -> str:
    key = str(record.get("record"))
    unit = UNITS.get(key.split(":", 1)[0], "")
    unit = f" {unit}" if unit else ""
    action = "opened" if record.get("control") == "reconcile_case_opened" else "extended"
    return (
        f"{key} expected {record.get('expected')}{unit}, found {record.get('actual')}{unit}, "
        f"case {record.get('case_id')} {action}, in {trace}"
    )


def _sort_request(
    summary: DaySummary,
    request_id: str,
    end: dict[str, Any],
    start: dict[str, Any],
    trace: str,
    sent_to: dict[str, Any] | None,
    labels: Mapping[str, str],
) -> None:
    kind = end.get("route") or start.get("route") or "unrouted"
    outcome = end.get("outcome")
    rule_ids = list(end.get("rule_ids") or [])
    if outcome == "completed":
        touches = int(end.get("human_touchpoints") or 0)
        after = f" after {touches} HR input" + ("" if touches == 1 else "s") if touches else ""
        summary.handled.setdefault(kind, []).append(f"{request_id}{after} in {trace}")
    elif outcome == "escalated":
        found = sent_to or {}
        people = found.get("recipients") or found.get("assigned_to") or []
        who = " and ".join(f"{p} ({labels[p]})" if p in labels else str(p) for p in people)
        line = f"{request_id} {kind} to {who or 'HR'}"
        case_file = str(end.get("case_file") or found.get("case_file") or "")
        if case_file:
            # The case store names a file relative to its folder; show it from the repo root.
            if not case_file.startswith(f"{CASES}/"):
                case_file = f"{CASES}/{case_file}"
            line += f", case file {case_file}"
        summary.escalated.append(f"{line}, in {trace}")
    elif outcome == "declined":
        rules = ", ".join(rule_ids) or "no rule named"
        summary.denied.append(f"{request_id} {kind} denied by {rules}, in {trace}")
    else:
        why = ", ".join(rule_ids) or end.get("cause")
        detail = f" ({why})" if why else ""
        summary.unfinished.append(f"{request_id} {kind} {outcome}{detail}, in {trace}")


def render_summary(
    summary: DaySummary,
    rules: Rules,
    *,
    first_name: str | None = None,
    request_ref: str | None = None,
) -> Rendered:
    """TPL-20 filled from the summary. The dry run leaves out the name and the reference."""
    slots: dict[str, Any] = {
        "first_name": first_name,
        "summary_day": summary.day,
        **summary.slots(),
    }
    if request_ref is not None:
        slots["request_ref"] = request_ref
    return render(TEMPLATE, slots, rules)


class SummaryStore:
    """What the agent database remembers: each day sent, and the last sandbox day seen."""

    def __init__(self, state: AgentState) -> None:
        self._state = state

    def _get(self, name: str) -> str | None:
        rows = self._state.query("SELECT value FROM loop_marks WHERE name = ?", name)
        return rows[0][0] if rows else None

    def _set(self, name: str, value: str) -> None:
        self._state.execute(
            "INSERT INTO loop_marks (name, value, ts) VALUES (?, ?, ?) "
            "ON CONFLICT (name) DO UPDATE SET value = excluded.value, ts = excluded.ts",
            name,
            value,
            clock.utc_now().isoformat(timespec="seconds"),
        )

    def record(self, day: str) -> dict[str, Any] | None:
        found = self._get(f"{MARK}{day}")
        return json.loads(found) if found else None

    def sent(self, day: str) -> dict[str, Any] | None:
        """The day's row once its notice was sent and read back, else None."""
        found = self.record(day)
        return found if found and found.get("state") == "sent" else None

    def pending(self, day: str) -> dict[str, Any] | None:
        """The day's row when a send started and did not finish, else None."""
        found = self.record(day)
        return found if found and found.get("state") == "sending" else None

    def begin(self, day: str, request_id: str, run_id: str) -> None:
        row = {"state": "sending", "request_id": request_id, "run_id": run_id}
        self._set(f"{MARK}{day}", json.dumps(row, sort_keys=True))

    def finish(self, day: str, notice: str) -> None:
        row = {**(self.record(day) or {}), "state": "sent", "notice": notice}
        row["sent_at"] = clock.utc_now().isoformat(timespec="seconds")
        self._set(f"{MARK}{day}", json.dumps(row, sort_keys=True))

    def day_seen(self) -> str | None:
        return self._get(SEEN)

    def see_day(self, day: str) -> None:
        self._set(SEEN, day)


def sent_in(state_db: Path, day: str) -> dict[str, Any] | None:
    """The day's sent row, read from the database file without changing it. None when the
    file does not exist yet or holds no row for the day."""
    if not Path(state_db).is_file():
        return None
    conn = sqlite3.connect(f"file:{Path(state_db).resolve()}?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT value FROM loop_marks WHERE name = ?", (f"{MARK}{day}",))
        found = rows.fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    row = json.loads(found[0]) if found else None
    return row if row and row.get("state") == "sent" else None
