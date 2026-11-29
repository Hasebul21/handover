"""EXPLAIN-01: answer "why was my request declined or escalated" from that request's own trace.

The router only recognises the question: type `other` with the signal label `asks_why_decided`.
Everything after that is code:

1. Check the sender (ID-01 to ID-03, and the cross-user checks that every feature shares).
2. Find the request reference in the sender's text. It is a fixed pattern, never read by a model.
3. Read the trace of that request: its `request_end` record holds the outcome and the rules, and
   its other records say whose request it was. The hash chain of the file must hold.
4. A request that is not the sender's own is declined by the cross-user rule (ID-02), and nothing
   about it is shown.
5. Otherwise the reply names the outcome, the rule that decided it (the first rule on the
   `request_end` record) and that rule's reason from `rule_meta`, and says what to do next. The
   words for the outcome and the next step are in the rules file. No model writes or checks
   any of it.

When the trace cannot be found, read or trusted, nothing is guessed. The sender is told so and a
case is opened for HR. Every lookup is one `explain_lookup` record in the trace of the question.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from handover.agent.common import employee_of, verify_sender
from handover.agent.request import Identity, Outcome
from handover.agent.request import RequestContext as Ctx
from handover.runtime.trace import genesis_hash, record_hash

ROUTE = "other"  # the route whose tool list covers identity, replies and cases
RULE = "EXPLAIN-01"
CROSS_USER_RULE = "ID-02"
REQUEST_REFERENCE = re.compile(r"\breq-\d{8}-\d{4}\b", re.IGNORECASE)
TRACE_FILES = "run-*.jsonl"


@dataclass(frozen=True)
class Found:
    """What a request's own trace says about it."""

    request_id: str
    run_id: str
    owner: str | None
    outcome: str
    rule_ids: tuple[str, ...]


@dataclass(frozen=True)
class Lookup:
    found: Found | None
    reason: str  # `found`, or why nothing was found. A fixed code, never text of the sender.


def references(text: str) -> list[str]:
    """The distinct request references in the text, in lower case, in the order seen."""
    seen: list[str] = []
    for match in REQUEST_REFERENCE.findall(text):
        ref = match.lower()
        if ref not in seen:
            seen.append(ref)
    return seen


def find_request(traces: Path, ref: str, *, rules: dict[str, Any]) -> Lookup:
    """Read the trace of request `ref` and return what it says, or the reason it cannot.

    `rules` is the raw rules document: the outcomes that can be explained, and the rules that
    have a reason. Only a file that holds a record of the request counts: a file that merely
    names the reference, such as an earlier question about it, is skipped. Every file that
    holds the request must have a hash chain that holds, or none of it is trusted. A request
    that was resumed in a later run has records in more than one file, and the last
    `request_end` wins."""
    needle = ref.encode()
    mine: list[dict[str, Any]] = []
    for path in sorted(traces.glob(TRACE_FILES)):
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if needle not in data or not _holds_request(data, ref):
            continue
        records = _chain(path, data)
        if records is None:
            return Lookup(None, "trace_chain_broken")
        mine.extend(r for r in records if r.get("request_id") == ref)
    if not mine:
        return Lookup(None, "not_in_traces")
    return _read(mine, ref, rules)


def _holds_request(data: bytes, ref: str) -> bool:
    """True when a line of the file is a record of the request itself. Only the lines that
    name the reference are parsed here. The hash chain is checked after, on candidates only."""
    needle = ref.encode()
    for raw in data.split(b"\n"):
        if needle not in raw:
            continue
        try:
            record = json.loads(raw)
        except ValueError:
            return True  # a damaged line that names it: the chain check refuses the file
        if isinstance(record, dict) and record.get("request_id") == ref:
            return True
    return False


def _chain(path: Path, data: bytes) -> list[dict[str, Any]] | None:
    """The records of a trace file, or None when its hash chain does not hold. A torn last
    line, from a run still writing, is left out."""
    run_id = path.stem
    previous = genesis_hash(run_id)
    records: list[dict[str, Any]] = []
    for number, raw in enumerate(data[: data.rfind(b"\n") + 1].split(b"\n")[:-1], start=1):
        try:
            record = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(record, dict) or record.get("seq") != number:
            return None
        if record.get("run_id") != run_id or record.get("prev_hash") != previous:
            return None
        if record_hash(record) != record.get("hash"):
            return None
        previous = record["hash"]
        records.append(record)
    return records


def _read(mine: list[dict[str, Any]], ref: str, rules: dict[str, Any]) -> Lookup:
    """What the records of one request say. `mine` holds only that request's records."""
    end = next((r for r in reversed(mine) if r.get("control") == "request_end"), None)
    if end is None:
        return Lookup(None, "no_end_record")
    explain = rules["explain"]
    outcome = end.get("outcome")
    if outcome not in explain["outcomes"]:
        return Lookup(None, "outcome_not_explained")
    rule_ids = tuple(str(r) for r in end.get("rule_ids") or [])
    if not rule_ids or rule_ids[0] not in rules["rule_meta"]:
        return Lookup(None, "no_rule_recorded")
    return Lookup(Found(ref, str(end["run_id"]), _owner(mine, end), outcome, rule_ids), "found")


def _owner(mine: list[dict[str, Any]], end: dict[str, Any]) -> str | None:
    """The employee a request belongs to: the verified employee its trace names, or None for a
    request with no verified owner, which nobody may ask about."""
    if end.get("employee_id"):
        return str(end["employee_id"])
    scoped = next(
        (r for r in mine if r.get("control") == "scope" and r.get("kind") == "employee"), None
    )
    return str(scoped["value"]) if scoped and scoped.get("value") else None


async def handle_explain(ctx: Ctx) -> Outcome:
    identity = await verify_sender(ctx, ROUTE, None, rule=RULE)
    if isinstance(identity, Outcome):
        return identity
    employee_id = employee_of(identity)
    raw = ctx.rules.raw
    refs = references(ctx.incoming.text())
    ref = refs[0] if len(refs) == 1 else None

    if ref is None:
        lookup = Lookup(None, "no_reference" if not refs else "several_references")
    else:
        lookup = find_request(ctx.run.trace_path.parent, ref, rules=raw)
    found = lookup.found
    owner_matches = None if found is None else found.owner == employee_id
    meta = raw["rule_meta"]
    decided = found.rule_ids[0] if found else None
    ctx.dispatcher.record_control(
        "explain_lookup",
        request_id=ctx.request_id,
        asked_ref=ref,
        found=found is not None,
        reason=lookup.reason,
        owner_matches=owner_matches,
        explained_outcome=found.outcome if found else None,
        explained_rule_ids=list(found.rule_ids) if found else None,
        decided_rule=decided,
        explained_run_id=found.run_id if found else None,
        rule_ids=[RULE],
    )

    if found is None:
        return await _trace_missing(ctx, identity, ref, lookup.reason)
    if not owner_matches:
        # Another employee's request, or one with no verified owner: the cross-user rule.
        sent = await ctx.reply_phrase(identity, ROUTE, "declined", CROSS_USER_RULE)
        return Outcome(
            "declined",
            [CROSS_USER_RULE],
            reply_sent=sent,
            employee_id=employee_id,
            route=ROUTE,
            fields={"cross_user": "request_of_another_employee"},
        )

    slots = {
        "asked_ref": found.request_id,
        "earlier_outcome": found.outcome,
        "decided_rule": decided,
        "rule_reason": meta[decided]["reason"],
        "next_step": found.outcome,
    }
    sent = await ctx.reply(identity, ROUTE, "TPL-19", slots, [RULE])
    return Outcome(
        "completed",
        [RULE],
        reply_sent=sent,
        employee_id=employee_id,
        route=ROUTE,
        fields={"explained_request": found.request_id},
    )


async def _trace_missing(ctx: Ctx, identity: Identity, ref: str | None, why: str) -> Outcome:
    """The trace cannot be found, read or trusted: say so, and open a case for HR."""
    employee_id = employee_of(identity)
    missing = ctx.rules.raw["explain"]["trace_missing"]
    case = await ctx.save_case(
        purpose="escalation",
        case_type=missing["case_type"],
        outcome=missing["outcome"],
        rule_ids=[RULE],
        route=ROUTE,
        identity=identity,
        writes_made=0,
        detail={"reason": "trace_not_found", "asked_ref": ref, "lookup": why},
    )
    ctx.dispatcher.record_control(
        "escalation",
        request_id=ctx.request_id,
        escalation_class=missing["case_type"],
        requester=employee_id,
        recipients=(ctx.last_case or {}).get("assigned_to", []),
        case_file=case,
        rule_ids=[RULE],
    )
    sent = await ctx.reply_phrase(identity, ROUTE, missing["reply_phrase"], RULE)
    return Outcome(
        missing["outcome"],
        [RULE],
        reply_sent=sent,
        case_file=case,
        employee_id=employee_id,
        route=ROUTE,
        fields={"lookup": why},
    )
