"""`handover evidence`: turn saved traces into the figures a judge can check.

Every number comes from a saved trace file (`request_end`, `run_summary` and the call
records), read the same way `trace show` reads it. Nothing here calls a model or a tool. The
two sources are the final live eval, which holds one trace per row run, and a saved run of the
tour's `submission` set. Each trace's hash chain is checked before its numbers are used.

Definitions, stated in the report as well:

- A request is one `request_end` record. Its outcome, `human_touchpoints`, `duration_ms` and
  `cost_usd` are the record's own values.
- A step is one model call or tool call that reached the state `completed`.
- A median is the 50th percentile and a percentile is the nearest rank, so every figure is a
  value that occurred in the traces.
- A request is judged against its scenario row: the row's n-th `expect.requests` entry is the
  expected outcome of the n-th request of that scenario in the run. A request the tour's stop
  cancelled is counted but not judged. A request with no row is counted but not judged.
- A request is escalated wrongly when it ended `escalated` and its row expects another outcome.
"""

import json
import math
import os
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from handover.audit.verify import verify_trace
from handover.runtime.trace import read_trace

BY_HAND = (
    "Assumption (the project author's, not measured): to handle one skill fund request by hand, a person "
    "would do these six steps: (1) open the email and read it; (2) check that the sender's "
    "address belongs to the employee ID in it; (3) look up the employee's fund balance for the "
    "year; (4) check the amount against the per-request cap and the balance; (5) record the "
    "payout in the ledger and check the new balance; (6) write the reply to the employee. "
    "Nothing in this repository measures how long a person takes for these steps."
)

# A template that no saved outbox shows is rendered from these synthetic slot values.
SYNTHETIC_SLOTS: dict[str, dict[str, Any]] = {"TPL-14": {"request_ref": "req-20261201-0001"}}


@dataclass(frozen=True)
class RequestFact:
    source: str
    run_id: str
    request_id: str
    trace: str
    route: str
    outcome: str
    cause: str | None
    touchpoints: int
    duration_ms: int
    cost_usd: float
    cost_estimated: bool
    calls: int
    completed_calls: list[str]
    scenario: str | None
    expected: str | None
    stopped: bool


@dataclass(frozen=True)
class RunFact:
    source: str
    run_id: str
    trace: str
    outcome: str | None
    model_impl: str | None
    rules_hash: str | None
    cost_usd: float
    cost_estimated_usd: float
    retries: int
    model_calls: int
    breaker_opened: bool
    breaker_records: int
    failed_calls_by_error: dict[str, int] = field(default_factory=dict)
    chain_ok: bool = False
    chain_reason: str | None = None


def percentile(values: list[float], p: float) -> float | None:
    """The nearest-rank percentile: the smallest value with at least p percent at or below it."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(ordered)))
    return ordered[rank - 1]


# --- reading traces ---


def scenario_index(scenarios: Path) -> tuple[dict[str, str], dict[str, list[str | None]]]:
    """Message ID and chat session to scenario ID, and each scenario's expected outcomes."""
    by_message: dict[str, str] = {}
    expected: dict[str, list[str | None]] = {}
    for path in sorted(scenarios.glob("*.yaml")):
        row = yaml.safe_load(path.read_text(encoding="utf-8"))
        for mail in row.get("inbox") or []:
            by_message.setdefault(str(mail["message_id"]), row["id"])
        for message in row.get("chat") or []:
            if message.get("session_id"):
                by_message.setdefault(str(message["session_id"]), row["id"])
        wanted = (row.get("expect") or {}).get("requests") or []
        expected[row["id"]] = [w.get("outcome") for w in wanted]
    return by_message, expected


def _scenario_of(start: dict[str, Any], by_message: dict[str, str]) -> str | None:
    if start.get("message_id") in by_message:
        return by_message[start["message_id"]]
    key = str(start.get("message_key") or "")
    return by_message.get(key.split(":")[0])


def _rel(path: Path, root: Path) -> str:
    return Path(os.path.relpath(path.resolve(), root.resolve())).as_posix()


def _facts_from_trace(
    path: Path,
    source: str,
    by_message: dict[str, str],
    expected: dict[str, list[str | None]],
    fixed_scenario: str | None,
    root: Path,
) -> tuple[list[RequestFact], RunFact]:
    records = read_trace(path).records
    run_id = records[0]["run_id"]
    verdict = verify_trace(path, run_id, live=False)
    starts = {r["request_id"]: r for r in records if r.get("control") == "request_start"}
    names: dict[str, str] = {}
    final: dict[str, str] = {}
    by_request: dict[str, list[str]] = defaultdict(list)
    estimated: set[str] = set()
    errors: Counter[str] = Counter()
    for r in records:
        if r.get("type") != "call":
            continue
        if "name" in r:
            names[r["call_id"]] = r["name"]
        if r.get("cost_estimated"):
            estimated.add(r.get("request_id", ""))
        if r.get("state") == "completed":
            final[r["call_id"]] = r["request_id"]
            by_request[r["request_id"]].append(r["call_id"])
        if r.get("state") == "failed":
            errors[str(r.get("error_class") or "unknown")] += 1
    ends = [r for r in records if r.get("control") == "request_end"]
    seen: Counter[str | None] = Counter()
    facts = []
    for end in ends:
        scenario = fixed_scenario
        if scenario is None and end["request_id"] in starts:
            scenario = _scenario_of(starts[end["request_id"]], by_message)
        want = expected.get(scenario or "", [])
        index = seen[scenario]
        seen[scenario] += 1
        stopped = end["outcome"] == "cancelled" or end.get("cause") == "stop"
        facts.append(
            RequestFact(
                source=source,
                run_id=run_id,
                request_id=end["request_id"],
                trace=_rel(path, root),
                route=str(end.get("route") or "unknown"),
                outcome=end["outcome"],
                cause=end.get("cause"),
                touchpoints=int(end.get("human_touchpoints") or 0),
                duration_ms=int(end.get("duration_ms") or 0),
                cost_usd=float(end.get("cost_usd") or 0.0),
                cost_estimated=end["request_id"] in estimated,
                calls=int(end.get("calls") or 0),
                completed_calls=[names.get(c, "unknown") for c in by_request[end["request_id"]]],
                scenario=scenario,
                expected=want[index] if index < len(want) else None,
                stopped=stopped,
            )
        )
    arming = next((r for r in records if r.get("control") == "arming"), {})
    summary = next((r for r in reversed(records) if r.get("control") == "run_summary"), {})
    run = RunFact(
        source=source,
        run_id=run_id,
        trace=_rel(path, root),
        outcome=summary.get("outcome"),
        model_impl=arming.get("model_impl"),
        rules_hash=arming.get("rules_hash"),
        cost_usd=float(summary.get("cost_usd") or 0.0),
        cost_estimated_usd=float(summary.get("cost_estimated_usd") or 0.0),
        retries=int(summary.get("retries") or 0),
        model_calls=int(summary.get("model_calls") or 0),
        breaker_opened=bool(summary.get("breaker_opened")),
        breaker_records=sum(1 for r in records if r.get("control") == "circuit_breaker"),
        failed_calls_by_error=dict(errors),
        chain_ok=verdict.ok,
        chain_reason=verdict.reason,
    )
    return facts, run


def collect_live_eval(
    live_dir: Path, scenarios: Path, root: Path = Path(".")
) -> tuple[list[RequestFact], list[RunFact]]:
    """Every `live-r*/rows/ROW/traces/run-*.jsonl` in a saved live eval."""
    by_message, expected = scenario_index(scenarios)
    facts: list[RequestFact] = []
    runs: list[RunFact] = []
    for path in sorted(live_dir.glob("live-r*/rows/*/traces/run-*.jsonl")):
        row_id = path.parents[1].name
        got, run = _facts_from_trace(path, "live eval", by_message, expected, row_id, root)
        facts += got
        runs.append(run)
    return facts, runs


def collect_tour(
    tour_dir: Path, scenarios: Path, root: Path = Path(".")
) -> tuple[list[RequestFact], list[RunFact]]:
    """Every `traces/run-*.jsonl` saved from a tour run. A request's row is found from its
    message ID, because one loop run carries the requests of several scenes."""
    by_message, expected = scenario_index(scenarios)
    facts: list[RequestFact] = []
    runs: list[RunFact] = []
    for path in sorted((tour_dir / "traces").glob("run-*.jsonl")):
        got, run = _facts_from_trace(path, "tour", by_message, expected, None, root)
        facts += got
        runs.append(run)
    return facts, runs


def read_row_results(live_dir: Path) -> list[tuple[str, dict[str, int], list[str]]]:
    """Per repeat of a saved live eval: the pass, fail and skipped counts and the failing rows,
    from `live-r*/eval-live.json` (what `handover eval --save` wrote)."""
    found = []
    for path in sorted(live_dir.glob("live-r*/eval-live.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        failing = sorted(r["row_id"] for r in data["rows"] if r["status"] == "fail")
        found.append((path.parent.name, data["counts"], failing))
    return found


# --- the figures ---


def summarise(facts: list[RequestFact]) -> dict[str, Any]:
    outcomes = Counter(f.outcome for f in facts)
    judged = [f for f in facts if f.expected is not None and not f.stopped]
    wanted_completion = [f for f in judged if f.expected == "completed"]
    seconds = [f.duration_ms / 1000 for f in facts]
    costs = [f.cost_usd for f in facts]
    free = [f for f in facts if f.touchpoints == 0]
    steps_free = Counter(name for f in free for name in f.completed_calls)
    return {
        "requests": len(facts),
        "outcomes": dict(outcomes),
        "touchpoints": dict(Counter(f.touchpoints for f in facts)),
        "completed_without_escalation": outcomes["completed"],
        "completed_no_touchpoint": sum(
            1 for f in facts if f.outcome == "completed" and not f.touchpoints
        ),
        "expected_completed": len(wanted_completion),
        "completed_of_expected_completed": sum(
            1 for f in wanted_completion if f.outcome == "completed"
        ),
        "escalated_wrongly": sum(
            1 for f in judged if f.outcome == "escalated" and f.expected != "escalated"
        ),
        "outcome_differs": sum(1 for f in judged if f.outcome != f.expected),
        "judged": len(judged),
        "unjudged": sum(1 for f in facts if f.expected is None and not f.stopped),
        "stopped_on_purpose": sum(1 for f in facts if f.stopped),
        "steps_without_human": sum(steps_free.values()),
        "steps_without_human_by_name": dict(steps_free),
        "steps_with_human": sum(len(f.completed_calls) for f in facts if f.touchpoints),
        "seconds_median": percentile(seconds, 50),
        "seconds_p95": percentile(seconds, 95),
        "seconds_max": max(seconds, default=None),
        "seconds_total": sum(seconds),
        "cost_median": percentile(costs, 50),
        "cost_p95": percentile(costs, 95),
        "cost_max": max(costs, default=None),
        "cost_total": sum(costs),
        "cost_estimated_requests": sum(1 for f in facts if f.cost_estimated),
        "calls_median": percentile([f.calls for f in facts], 50),
    }


# --- T-18 on a saved trace ---


def t18_problems(records: list[dict], notices: list[dict]) -> list[str]:
    """T-18 on one S-FUND-01 run: no person was needed and every write was read back.

    It is the check in tests/test_t18_touchpoints.py, applied to a saved trace and the saved
    outbox files instead of a fresh stub run."""
    problems: list[str] = []
    ends = [r for r in records if r.get("control") == "request_end"]
    if len(ends) != 1 or ends[0].get("outcome") != "completed":
        return ["the run does not hold exactly one completed request"]
    if ends[0].get("human_touchpoints") != 0:
        problems.append(f"human_touchpoints is {ends[0].get('human_touchpoints')}, not 0")
    if any(r.get("control") == "approval" for r in records):
        problems.append("the run holds an approval record")
    states: dict[str, list[str]] = {}
    calls: dict[str, dict] = {}
    for r in records:
        if r.get("type") == "call":
            states.setdefault(r["call_id"], []).append(r["state"])
            calls.setdefault(r["call_id"], {}).update(r)
    writes = [
        c
        for c, v in calls.items()
        if v.get("effect") == "reversible_write" and "completed" in states[c]
    ]
    if {calls[w]["name"] for w in writes} != {"append_fund_ledger", "send_message"}:
        problems.append(f"the writes are {sorted(calls[w]['name'] for w in writes)}")
    read_backs: dict[str, str] = {}
    for write in writes:
        readers = [
            c
            for c, v in calls.items()
            if v.get("verifies") == write
            and states[c][-1] == "completed"
            and v.get("effect") == "read"
        ]
        name = calls[write]["name"]
        if not readers:
            problems.append(f"{name} has no read-back")
            continue
        read_backs[write] = readers[0]
        done = next(
            r["seq"] for r in records if r.get("call_id") == write and r["state"] == "completed"
        )
        began = next(
            r["seq"] for r in records if r.get("call_id") == readers[0] and r["state"] == "started"
        )
        if began <= done:
            problems.append(f"the read-back of {name} started before the write completed")
    ledger = [w for w in writes if calls[w]["name"] == "append_fund_ledger" and w in read_backs]
    sends = [w for w in writes if calls[w]["name"] == "send_message"]
    if ledger and sends:
        readback_done = max(r["seq"] for r in records if r.get("call_id") == read_backs[ledger[0]])
        proposed = min(r["seq"] for r in records if r.get("call_id") == sends[0])
        if proposed <= readback_done:
            problems.append("the reply was proposed before the ledger read-back completed")
    if [n.get("template_id") for n in notices] != ["TPL-04"]:
        problems.append(f"the outbox holds {[n.get('template_id') for n in notices]}, not TPL-04")
    elif json.dumps(notices).count("50.00 USD") != 2:
        problems.append("the reply does not show 50.00 USD twice")
    return problems


# --- the report ---


def _fmt_s(value: float | None) -> str:
    return "none" if value is None else f"{value:.1f} s"


def _fmt_usd(value: float | None) -> str:
    return "none" if value is None else f"{value:.6f}"


def _pct(part: int, whole: int) -> str:
    return "none" if not whole else f"{100 * part / whole:.1f}%"


def _counts(counter: dict[Any, int]) -> str:
    items = sorted(counter.items(), key=lambda kv: (-kv[1], str(kv[0])))
    return ", ".join(f"{k} {v}" for k, v in items) or "none"


Source = tuple[str, str, list[RequestFact], list[RunFact]]


def render_evidence(
    sources: list[Source],
    *,
    t18: list[tuple[str, list[str]]],
    by_hand: bool,
    row_results: list[tuple[str, dict[str, int], list[str]]] | None = None,
) -> str:
    """The EVIDENCE.md text. Each source is (title, folder, request facts, run facts)."""
    sums = [summarise(facts) for _, _, facts, _ in sources]
    out: list[str] = ["# Evidence for autonomy and usefulness", ""]
    out.append(
        "`handover evidence` computes every figure in the tables on this page from saved trace "
        "files, and it checks each trace's hash chain first. The sentences around the tables "
        "and the one assumption in the section on time are written by hand. The live runs used "
        "`anthropic/claude-haiku-5.5`. All data is synthetic."
    )
    out.append("")
    live = next((i for i, s in enumerate(sources) if s[0].startswith("Final live eval")), None)
    if live is not None:
        s = sums[live]
        free = s["touchpoints"].get(0, 0)
        books = s["steps_without_human_by_name"].get("book_event", 0)
        handoff = s["outcomes"].get("escalated", 0) + s["outcomes"].get("needs_info", 0)
        matched = s["judged"] - s["outcome_differs"]
        out += [
            "## The autonomy claim",
            "",
            f"In the final live eval, {s['completed_of_expected_completed']} of the "
            f"{s['expected_completed']} requests that the scenario rows expect to complete "
            f"({_pct(s['completed_of_expected_completed'], s['expected_completed'])}) completed "
            f"with no person involved. {free} of {s['requests']} requests had zero human "
            f"touchpoints, and {s['steps_without_human']} steps ran without a human. "
            f"The outcome matched the row for {matched} of {s['judged']} requests "
            f"({_pct(matched, s['judged'])}).",
            "",
            f"{handoff} requests ended by handing the case or a question to a person, "
            "as the rules require. Those hand-offs are not touchpoints under the T-18 "
            "definition, because the request itself needed no approval or chat input, but a "
            "person acts after them. "
            "Booking a meeting needs HR's confirm in the chat by design (MEET-07), and "
            f"{books} bookings ran in the live eval, so the one path that needs a person is "
            "not in these figures.",
            "",
        ]
    out += [
        "## Sources",
        "",
        "| Source | Folder | Runs | Requests | Model | Rules hash | Hash chains verified |",
    ]
    out.append("|---|---|---|---|---|---|---|")
    for (title, folder, _facts, runs), s in zip(sources, sums, strict=True):
        hashes = sorted({(r.rules_hash or "")[:8] for r in runs})
        models = sorted({r.model_impl or "unknown" for r in runs})
        ok = sum(1 for r in runs if r.chain_ok)
        out.append(
            f"| {title} | `{folder}` | {len(runs)} | {s['requests']} | {', '.join(models)} | "
            f"{', '.join(f'`{h}`' for h in hashes)} | {ok} of {len(runs)} |"
        )
    out.append("")
    out += ["## The figures", "", "| Figure | " + " | ".join(t for t, *_ in sources) + " |"]
    out.append("|---|" + "---|" * len(sources))

    def row(label: str, cell) -> None:
        out.append(
            f"| {label} | "
            + " | ".join(cell(s, src) for s, src in zip(sums, sources, strict=True))
            + " |"
        )

    row("Requests handled", lambda s, _: str(s["requests"]))
    row("Outcomes", lambda s, _: _counts(s["outcomes"]))
    row(
        "Requests by number of human touchpoints",
        lambda s, _: ", ".join(f"{v} with {k}" for k, v in sorted(s["touchpoints"].items())),
    )
    row(
        "Completed without escalation, of all requests",
        lambda s, _: (
            f"{s['completed_without_escalation']} of {s['requests']} ({_pct(s['completed_without_escalation'], s['requests'])})"
        ),
    )
    row(
        "Completed, of the requests whose row expects completion",
        lambda s, _: (
            f"{s['completed_of_expected_completed']} of {s['expected_completed']} ({_pct(s['completed_of_expected_completed'], s['expected_completed'])})"
        ),
    )
    row("Escalated wrongly", lambda s, _: str(s["escalated_wrongly"]))
    row(
        "Outcome differs from the row (any kind)",
        lambda s, _: f"{s['outcome_differs']} of {s['judged']} judged",
    )
    row(
        "Stopped on purpose by the tour (counted, not judged)",
        lambda s, _: str(s["stopped_on_purpose"]),
    )
    row("Steps that ran without a human", lambda s, _: str(s["steps_without_human"]))
    row("Steps with a human (a confirm)", lambda s, _: str(s["steps_with_human"]))
    row(
        "Seconds per request: median, 95th percentile, longest",
        lambda s, _: (
            f"{_fmt_s(s['seconds_median'])}, {_fmt_s(s['seconds_p95'])}, {_fmt_s(s['seconds_max'])}"
        ),
    )
    row(
        "Model cost per request, USD: median, 95th percentile, largest",
        lambda s, _: (
            f"{_fmt_usd(s['cost_median'])}, {_fmt_usd(s['cost_p95'])}, {_fmt_usd(s['cost_max'])}"
        ),
    )
    row(
        "Model cost per run, USD: median, total",
        lambda s, src: (
            f"{_fmt_usd(percentile([r.cost_usd for r in src[3]], 50))}, {_fmt_usd(sum(r.cost_usd for r in src[3]))}"
        ),
    )
    row(
        "Requests whose cost is an estimate (a cut-off call)",
        lambda s, _: str(s["cost_estimated_requests"]),
    )
    row("Model call retries", lambda s, src: str(sum(r.retries for r in src[3])))
    row(
        "Runs where the breaker opened",
        lambda s, src: f"{sum(1 for r in src[3] if r.breaker_opened)} of {len(src[3])}",
    )
    row(
        "Failed model or tool calls, by error class",
        lambda s, src: _counts(
            dict(sum((Counter(r.failed_calls_by_error) for r in src[3]), Counter()))
        ),
    )
    out.append("")
    out.append(
        "A median is the 50th percentile and a percentile is the nearest rank, so each figure "
        "is a value that occurred in a trace. A touchpoint is an approval or a chat input that a "
        "request needed after it arrived (`human_touchpoints` on `request_end`). A step is one "
        "model call or tool call that reached the state `completed`."
    )
    out.append("")

    out += ["## Human touchpoints by route", ""]
    out.append("| Source | Route | Requests | With a touchpoint | Completed |")
    out.append("|---|---|---|---|---|")
    for title, _, facts, _ in sources:
        routes: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
        for f in facts:
            routes[f.route][0] += 1
            routes[f.route][1] += 1 if f.touchpoints else 0
            routes[f.route][2] += 1 if f.outcome == "completed" else 0
        for name in sorted(routes):
            n, t, c = routes[name]
            label = "no route (unclear or unsupported)" if name == "unknown" else f"`{name}`"
            out.append(f"| {title} | {label} | {n} | {t} | {c} |")
    out.append("")

    out += ["## Steps that ran without a human", ""]
    out.append("| Source | Step (tool or model call) | Times completed |")
    out.append("|---|---|---|")
    for (title, *_), s in zip(sources, sums, strict=True):
        for name, count in sorted(
            s["steps_without_human_by_name"].items(), key=lambda kv: (-kv[1], kv[0])
        ):
            label = f"model call, `{name}`" if "/" in name else f"`{name}`"
            out.append(f"| {title} | {label} | {count} |")
    out.append("")

    if row_results:
        out += ["## Row results in the saved live eval", ""]
        out.append(
            "These counts come from each repeat's `eval-live.json`. A row can fail on a check "
            "other than its outcome, such as the number of route records."
        )
        out.append("")
        out.append("| Repeat | Pass | Fail | Skipped (stub only) | Failing rows |")
        out.append("|---|---|---|---|---|")
        for repeat, counts, failing in row_results:
            out.append(
                f"| {repeat} | {counts['pass']} | {counts['fail']} | {counts['skipped']} | "
                f"{', '.join(failing) or 'none'} |"
            )
        out.append("")

    out += ["## Where the agent differs from its scenario rows", ""]
    out.append(
        "Each line is a request whose outcome differs from its row. Nothing is edited to hide it. "
        "A row that expects `completed` and gets `escalated` counts as escalated wrongly, even "
        "when the escalation is the safe choice."
    )
    out.append("")
    out.append("| Source | Row | Expected | Got | Requests | Example trace |")
    out.append("|---|---|---|---|---|---|")
    for title, _, facts, _ in sources:
        groups: dict[tuple[str | None, str | None, str], list[RequestFact]] = defaultdict(list)
        for f in facts:
            if f.expected is not None and not f.stopped and f.outcome != f.expected:
                groups[(f.scenario, f.expected, f.outcome)].append(f)
        for (scenario, expected, got), items in sorted(groups.items(), key=lambda kv: str(kv[0])):
            out.append(
                f"| {title} | {scenario} | {expected} | {got} | {len(items)} | `{items[0].trace}` |"
            )
    out.append("")

    out += ["## Time handled by the agent for one routine request", ""]
    out.append(
        "The routine request is S-FUND-01: an employee asks for a skill fund payout of USD 50."
    )
    out.append("")
    if live is not None:
        out.append(
            "| Repeat | Request | Seconds from request start to request end | Calls | Trace |"
        )
        out.append("|---|---|---|---|---|")
        for f in sources[live][2]:
            if f.scenario == "S-FUND-01":
                repeat = next((p for p in f.trace.split("/") if p.startswith("live-r")), "")
                out.append(
                    f"| {repeat} | `{f.request_id}` | {f.duration_ms / 1000:.1f} | {f.calls} | `{f.trace}` |"
                )
        out.append("")
        first = next((f for f in sources[live][2] if f.scenario == "S-FUND-01"), None)
        if first is not None:
            steps = ", ".join(
                f"{n}. {'model call' if '/' in name else name}"
                for n, name in enumerate(first.completed_calls, start=1)
            )
            out += [
                f"The agent's steps in the first run, in the order they completed: {steps}.",
                "",
            ]
    if by_hand:
        out += [BY_HAND, ""]
        out.append(
            "No time saved is stated. The page computes only the time the agent took, from "
            "`duration_ms`. It has no by-hand time to subtract, so it states no saving."
        )
        out.append("")

    out += ["## T-18 on the final run", ""]
    for repeat, problems in t18:
        verdict = "pass" if not problems else "FAIL: " + "; ".join(problems)
        out.append(f"- `{repeat}`, S-FUND-01: {verdict}")
    out += [
        "",
        "T-18 requires zero human touchpoints, no approval record, a completed read-back after "
        "each write, and a reply that was proposed after the ledger read-back.",
        "",
    ]

    out += ["## Limits of these numbers", ""]
    limits = [
        "The live eval ran 33 of the 73 scenario rows. The other 40 rows are marked `stub` and "
        "need the scripted model, so no live figure covers them.",
        "Each row ran 3 times (99 runs). The runs share one model and one day, so they are not "
        "independent samples of the world.",
        "Seconds per request include the live model's latency. The tour's sandbox adds simulated "
        "latency to some reads (`tour/sandbox.yaml`), so tour seconds are not live-system speed.",
        "A cost marked as an estimate belongs to a call that was cut off, so its cost is not the "
        "provider's.",
        "The tour's scene C7 and its harness scenes ran in a separate sandbox, outside the saved "
        "traces, so they are not counted.",
        "The live eval and the tour ran at different commits, so their rules hashes differ. The "
        "only rules change between them is the wording of the replies, listed in the README of "
        "the tour's folder.",
    ]
    out += [f"- {line}" for line in limits]
    out.append("")
    return "\n".join(out)


# --- replies.md ---


def collect_outbox(folder: Path) -> dict[str, list[tuple[Path, dict]]]:
    """Saved outbox files under a folder, grouped by template ID, in path order."""
    found: dict[str, list[tuple[Path, dict]]] = defaultdict(list)
    for path in sorted(folder.glob("**/mailbox-outbox/*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("template_id"):
            found[data["template_id"]].append((path, data))
    return found


def render_replies(rules: Any, outboxes: dict[str, list[tuple[Path, dict]]], root: Path) -> str:
    """One page: every template as rendered in the outbox, with the phrase variants."""
    from handover.agent.templates import render

    templates = rules.data.templates.items()
    shown: dict[str, tuple[str, str, str, str, str]] = {}
    for template_id in sorted(templates):
        if template_id in outboxes:
            path, data = outboxes[template_id][0]
            origin = f"the saved outbox file `{_rel(path, root)}`"
            shown[template_id] = (data["to"], data["kind"], data["subject"], data["body"], origin)
        elif template_id in SYNTHETIC_SLOTS:
            rendered = render(template_id, SYNTHETIC_SLOTS[template_id], rules)
            origin = "the template with synthetic values, because no saved outbox file holds it"
            shown[template_id] = (
                "a synthetic address",
                "reply",
                rendered.subject,
                rendered.body,
                origin,
            )
    out = [
        "# Reply templates as rendered",
        "",
        "Every template, as the outbox holds it. Code fills each one from fixed text and "
        "checked values, and the model writes none of it (PRIV-02). Each example comes from a "
        "saved outbox file, except where its line says otherwise. All names and addresses are "
        "synthetic.",
        "",
        "| Template | Subject | Words |",
        "|---|---|---|",
    ]
    for template_id, (_to, _kind, subject, body, _origin) in shown.items():
        out.append(f"| {template_id} | {subject} | {len(body.split())} |")
    out.append("")
    for template_id in sorted(templates):
        template = templates[template_id]
        out += [f"## {template_id}", "", f"When: {template.when}.", ""]
        if template_id in shown:
            to, kind, subject, body, origin = shown[template_id]
            out += [
                f"Shown from {origin}, to {to} ({kind}):",
                "",
                f"> **Subject:** {subject}",
                ">",
                f"> {body}",
                "",
            ]
        else:
            out += ["No saved outbox file holds this template.", ""]
        if template.phrases:
            out += ["Phrases this template can carry:", ""]
            out += [f"- `{key}`: {text}" for key, text in template.phrases.items()]
            out.append("")
    return "\n".join(out)


def evidence_command(args: Any) -> int:
    """`handover evidence`: write EVIDENCE.md and replies.md from saved runs."""
    from handover.policy.rules import load_rules

    root = Path(".")
    scenarios = root / args.scenarios
    live_dir = Path(args.live)
    facts, runs = collect_live_eval(live_dir, scenarios, root)
    if not runs:
        print(f"handover evidence: no live traces under {live_dir}")
        return 1
    sources: list[Source] = [("Final live eval", _rel(live_dir, root), facts, runs)]
    tour_dir = Path(args.tour) if args.tour else None
    if tour_dir is not None:
        tour_facts, tour_runs = collect_tour(tour_dir, scenarios, root)
        if not tour_runs:
            print(f"handover evidence: no traces under {tour_dir}/traces")
            return 1
        sources.append(("Tour, submission set", _rel(tour_dir, root), tour_facts, tour_runs))
    t18 = []
    for repeat in sorted(p.name for p in live_dir.glob("live-r*")):
        row = live_dir / repeat / "rows" / "S-FUND-01"
        traces = sorted((row / "traces").glob("run-*.jsonl"))
        notices = [
            json.loads(p.read_text("utf-8"))
            for p in sorted((row / "mailbox-outbox").glob("*.json"))
        ]
        t18.append(
            (
                repeat,
                t18_problems(read_trace(traces[0]).records, notices) if traces else ["no trace"],
            )
        )
    text = render_evidence(sources, t18=t18, by_hand=True, row_results=read_row_results(live_dir))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    print(f"wrote {out}")
    broken = [r for _, _, _, rs in sources for r in rs if not r.chain_ok]
    for run in broken:
        print(f"hash chain broken: {run.trace}: {run.chain_reason}")
    if args.replies_from:
        rules = load_rules(root / args.rules)
        page = render_replies(rules, collect_outbox(Path(args.replies_from)), root)
        replies = Path(args.replies_out)
        replies.parent.mkdir(parents=True, exist_ok=True)
        replies.write_text(page + "\n", encoding="utf-8")
        print(f"wrote {replies}")
    return 1 if broken or any(problems for _, problems in t18) else 0
