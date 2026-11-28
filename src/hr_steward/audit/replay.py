"""`hr-steward replay RUN_ID`: check a saved run's decisions without running it live.

The replay reads the trace. It feeds each recorded model reply through the scripted model
and the router's own decision code, and each recorded call through the same policy hooks,
with the run's counters rebuilt from the trace. Then it compares each decision and rule ID
with what the trace says.

It builds the dispatcher with adapters that refuse to run and no live model client, and a
writer that refuses to write. It makes no network request and writes no trace record.
Every line it prints starts with `REPLAY, not live:`.

It shows that the rules give the same decisions on the same inputs. It does not show that a
live model would decide the same. A decision that rests on a value the trace does not hold
is reported as not comparable, never as a match.
"""

import asyncio
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from hr_steward.agent.scope import RequestScope
from hr_steward.policy.hooks import build_hooks
from hr_steward.policy.rules import Rules
from hr_steward.router.router import decide_route
from hr_steward.runtime.dispatcher import Dispatcher, Proposal
from hr_steward.runtime.hooks import Decision, HookSet, RunSnapshot
from hr_steward.runtime.model import ModelRequest
from hr_steward.runtime.stub_model import Reply, ScriptedModel
from hr_steward.runtime.tools import CATALOGUE, ToolRegistry, ToolResult
from hr_steward.runtime.trace import read_trace

PREFIX = "REPLAY, not live:"
MASKED = "[redacted"
Record = dict[str, Any]


class ReplayViolation(AssertionError):
    """The replay tried to run an adapter or write a record. It never may."""


class _RefusingWriter:
    """Stands in for the trace writer. Replay decides; it never writes."""

    def __init__(self) -> None:
        self.lock = threading.RLock()

    def append(self, record: dict[str, Any], *, fsync: bool = False) -> dict[str, Any]:
        raise ReplayViolation("replay must not write a trace record")


class _ReplayScope(RequestScope):
    """The request scope rebuilt from `scope` records. Values are masked on both sides."""

    def recipient_allowed(self, request_id: str, address: Any) -> bool:
        return isinstance(address, str) and address in self._recipients[request_id]

    def grant(self, record: Record) -> None:
        request_id, value = record["request_id"], record.get("value")
        if record.get("kind") == "employee":
            self._employee[request_id] = value
        elif record.get("kind") == "recipient":
            self._recipients[request_id].add(value)
        elif record.get("kind") == "case":
            self._cases[request_id][value] = record.get("owner")


@dataclass
class ReplayReport:
    matched: int = 0
    mismatched: int = 0
    not_comparable: int = 0
    adapter_calls: int = 0
    lines: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.mismatched == 0


def replay(trace_path: Path, rules: Rules, out: Callable[[str], None] = print) -> ReplayReport:
    report = ReplayReport()

    def say(text: str) -> None:
        line = f"{PREFIX} {text}"
        report.lines.append(line)
        out(line)

    records = read_trace(trace_path).records
    arming = next((r for r in records if r.get("control") == "arming"), None)
    if arming is None:
        say("the trace has no arming record, nothing to replay")
        report.mismatched += 1
        return report
    say(f"run {arming['run_id']} from {trace_path.name}, decisions from code, not a live model")
    if arming.get("rules_hash") != rules.sha256:
        say("the rules file changed since this run, so decisions may differ")
    cap = (arming.get("budgets") or {}).get("cost_cap_usd")

    def refuse(name: str) -> Callable[[dict[str, Any]], Any]:
        async def adapter(args: dict[str, Any]) -> ToolResult:
            report.adapter_calls += 1
            raise ReplayViolation(f"replay must not run the {name} adapter")

        return adapter

    registry = ToolRegistry()
    for name in CATALOGUE:
        registry.register_declared(name, refuse(name))
    scope = _ReplayScope()
    hooks = build_hooks(rules, cost_cap_usd=cap).merged(HookSet.of(scope.hooks()))
    replies = [
        Reply(r["reply_redacted"], cost_usd=r.get("cost_usd") or 0.0)
        for r in records
        if r.get("type") == "call" and r.get("state") == "completed" and "reply_redacted" in r
    ]
    model_name = next(
        (r["name"] for r in records if r.get("state") == "proposed" and r.get("kind") == "model"),
        "replay-model",
    )
    model = ScriptedModel(replies, name=model_name)
    dispatcher = Dispatcher(
        _RefusingWriter(),  # type: ignore[arg-type]
        model=model,
        tools=registry,
        hooks=hooks,
        max_attempts=int((arming.get("budgets") or {}).get("max_attempts") or 3),
    )
    asyncio.run(_walk(records, arming, rules, dispatcher, model, scope, report, say))
    say(
        f"{report.matched} decisions match, {report.mismatched} differ, "
        f"{report.not_comparable} not comparable; {report.adapter_calls} adapter calls, "
        "0 trace records written"
    )
    return report


async def _walk(
    records: list[Record],
    arming: Record,
    rules: Rules,
    dispatcher: Dispatcher,
    model: ScriptedModel,
    scope: _ReplayScope,
    report: ReplayReport,
    say: Callable[[str], None],
) -> None:
    began = _moment(arming["ts"])
    proposed: dict[str, Record] = {}
    last_state: dict[str, str] = {}
    replies: dict[str, dict[str, Any]] = {}
    cost = 0.0
    request_cost: dict[str, float] = {}
    stop_seq: int | None = None
    # The feature and tool switches in force at each point of the trace (STOP-02, STOP-03).
    paused: set[str] = set()
    tools_off: set[str] = set()

    def switch_rule(first: Record) -> str | None:
        if first.get("kind") == "tool" and first.get("name") in tools_off:
            return "STOP-03"
        if first.get("feature") in paused:
            return "STOP-02"
        return None

    def snapshot(record: Record) -> RunSnapshot:
        return RunSnapshot(
            steps=len(proposed),
            cost_usd=cost,
            elapsed_s=(_moment(record["ts"]) - began).total_seconds(),
        )

    def compare(call_id: str, live: Record, decision: Decision, label: str) -> None:
        first = proposed[call_id]
        name = first.get("name")
        if live["state"] == "denied":
            same = (not decision.allowed) and decision.policy_rule == live.get("policy_rule")
            want = f"denied by {live.get('policy_rule')}"
        else:
            same = decision.allowed and list(decision.rule_ids) == (live.get("rule_ids") or [])
            want = f"allowed with {', '.join(live.get('rule_ids') or []) or 'no rules'}"
        got = (
            f"allowed with {', '.join(decision.rule_ids) or 'no rules'}"
            if decision.allowed
            else f"denied by {decision.policy_rule}"
        )
        where = f"#{live['seq']} {call_id} {name} {label}"
        if same:
            report.matched += 1
            say(f"{where}: {want}, match")
        elif _masked(first.get("args_redacted")):
            report.not_comparable += 1
            say(f"{where}: trace {want}, replay {got}; not comparable, an argument is masked")
        else:
            report.mismatched += 1
            say(f"{where}: trace {want}, replay {got}; MISMATCH")

    for record in records:
        if record["type"] == "control":
            control = record["control"]
            if control == "stop_requested" and stop_seq is None:
                stop_seq = record["seq"]
            elif control == "switches":
                paused.update(record.get("paused_features") or [])
                tools_off.update(record.get("tools_off") or [])
            elif control == "switch_flipped":
                held = paused if record.get("size") == "feature" else tools_off
                if record.get("state") in ("paused", "off"):
                    held.add(str(record.get("name")))
                else:
                    held.discard(str(record.get("name")))
            elif control == "scope":
                scope.grant(record)
            elif control == "route":
                _compare_route(record, rules, replies, report, say)
            continue

        call_id, state = record["call_id"], record["state"]
        previous = last_state.get(call_id)
        last_state[call_id] = state
        if state == "proposed":
            proposed[call_id] = record
            continue
        first = proposed.get(call_id)
        if first is None:
            continue
        if state in ("allowed", "denied") and previous == "proposed":
            decision = dispatcher.decide_offline(
                _proposal(first),
                snapshot=snapshot(first),
                max_cost_usd=float(first.get("max_cost_usd") or 0.0),
                stopped=stop_seq is not None,
                request_cost_usd=request_cost.get(first.get("request_id", ""), 0.0),
                repeat=int(first.get("repeat") or 1),
                switched=switch_rule(first),
            )
            compare(call_id, record, decision, "when proposed")
        elif state == "denied" and previous == "queued":
            decision = dispatcher.decide_offline(
                _proposal(first),
                snapshot=snapshot(record),
                max_cost_usd=float(first.get("max_cost_usd") or 0.0),
                request_cost_usd=request_cost.get(first.get("request_id", ""), 0.0),
                repeat=int(first.get("repeat") or 1),
            )
            compare(call_id, record, decision, "as it left the queue")
        elif state == "cancelled" and previous == "queued":
            if record.get("stop"):
                if stop_seq is not None and stop_seq < record["seq"]:
                    report.matched += 1
                    say(f"#{record['seq']} {call_id}: cancelled in the queue by the stop, match")
                else:
                    report.mismatched += 1
                    say(
                        f"#{record['seq']} {call_id}: cancelled by a stop that never came; MISMATCH"
                    )
            elif record.get("switched"):
                rule = switch_rule(first)
                if rule is not None and rule == record.get("policy_rule"):
                    report.matched += 1
                    say(f"#{record['seq']} {call_id}: cancelled in the queue by {rule}, match")
                else:
                    report.mismatched += 1
                    say(
                        f"#{record['seq']} {call_id}: cancelled by a switch that was not on;"
                        " MISMATCH"
                    )
            else:
                say(f"#{record['seq']} {call_id}: withdrawn, an earlier plan step did not complete")
        elif state == "started" and stop_seq is not None:
            report.mismatched += 1
            say(f"#{record['seq']} {call_id}: started after the stop; MISMATCH")
        elif state == "started" and switch_rule(first) is not None:
            report.mismatched += 1
            say(f"#{record['seq']} {call_id}: started while switched off; MISMATCH")
        elif state in ("completed", "failed", "cancelled", "unknown"):
            if first.get("kind") == "model":
                spent = float(record.get("cost_usd") or 0.0)
                cost += spent
                rid = first.get("request_id", "")
                request_cost[rid] = request_cost.get(rid, 0.0) + spent
                if state == "completed" and "reply_redacted" in record:
                    reply = await model.complete(ModelRequest(messages=[]))
                    replies[call_id] = reply.content


def _compare_route(
    record: Record,
    rules: Rules,
    replies: dict[str, dict[str, Any]],
    report: ReplayReport,
    say: Callable[[str], None],
) -> None:
    where = f"#{record['seq']} route"
    routes = rules.data.routes
    if record.get("decided_by") == "channel":
        channel = routes.channels.get(record.get("channel"))
        same = channel is not None and channel.route == record.get("route")
        verdict = "match" if same else "MISMATCH"
        report.matched += same
        report.mismatched += not same
        say(f"{where}: {record.get('route')} by channel {record.get('channel')}, {verdict}")
        return
    reply = replies.get(record.get("call_id") or "")
    if reply is None or "ROUTE-05" in (record.get("rule_ids") or []) or _masked(reply.get("type")):
        report.not_comparable += 1
        say(f"{where}: not comparable, the reply or the excluded label is not in the trace")
        return
    try:
        decision = decide_route(reply, routes)
    except (KeyError, TypeError, ValueError):
        report.not_comparable += 1
        say(f"{where}: not comparable, the recorded reply is masked")
        return
    live = (record.get("outcome_kind"), record.get("route"), record.get("rule_ids") or [])
    got = (decision.kind, decision.route, list(decision.rule_ids))
    if live == got:
        report.matched += 1
        say(f"{where}: {got[0]} {got[1] or ''} {', '.join(got[2])} from the recorded reply, match")
    else:
        report.mismatched += 1
        say(f"{where}: trace {live}, replay {got}; MISMATCH")


def _proposal(record: Record) -> Proposal:
    common: dict[str, Any] = {
        "reason": record.get("reason") or "",
        "request_id": record["request_id"],
        "step": int(record.get("step") or 1),
        "feature": record.get("feature") or "route",
        "route": record.get("route"),
        "parent_call_id": record.get("parent_call_id"),
        "retry_of": record.get("retry_of"),
        "verifies": record.get("verifies"),
        "attempt": int(record.get("attempt") or 1),
    }
    if record.get("kind") == "model":
        request = ModelRequest(messages=[], prompt_id=record.get("prompt_id"))
        return Proposal.model(request, **common)
    return Proposal.tool(record["name"], record.get("args_redacted") or {}, **common)


def _masked(value: Any) -> bool:
    if isinstance(value, str):
        return value.startswith(MASKED)
    if isinstance(value, dict):
        return any(_masked(v) for v in value.values())
    if isinstance(value, list):
        return any(_masked(v) for v in value)
    return False


def _moment(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))
