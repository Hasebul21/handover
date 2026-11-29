"""The live side of the portal: the run in progress, its step cards, the state changes it
made, the header, the trace viewer and the Safety scoreboard.

Everything here reads: the run traces, the run locks and the saved test results. The cards
are a view of the trace records, built on the server, so the page only draws them. A run
is live while its process holds `traces/<run_id>/run.lock`; a `handover run` loop is
active while it holds `traces/loop.lock`.
"""

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from handover.portal.mask import scrub
from handover.portal.requests import trace_files
from handover.portal.viewer import NotFound, Viewer
from handover.portal.workspace import Workspace
from handover.runtime.control_trace import control_files
from handover.runtime.stopfile import RUN_ID

CALL_CHIPS = {
    "proposed": ("wait", "Proposed"),
    "allowed": ("wait", "Allowed"),
    "queued": ("wait", "Queued"),
    "started": ("wait", "Running"),
    "cancel_requested": ("wait", "Stopping"),
    "completed": ("ok", "Completed"),
    "denied": ("todo", "Denied"),
    "failed": ("todo", "Failed"),
    "unknown": ("opt", "Unknown"),
    "cancelled": ("grey", "Cancelled"),
}
OUTCOME_CHIPS = {
    "completed": ("ok", "Completed"),
    "declined": ("todo", "Declined"),
    "failed": ("todo", "Failed"),
    "escalated": ("opt", "Escalated"),
    "needs_info": ("grey", "Needs info"),
    "cancelled": ("grey", "Cancelled"),
    "stopped": ("grey", "Stopped"),
}
# Budget and scope rules that every allowed call cites; a card shows the ones that matter.
EVERY_CALL = frozenset(
    {"BUDGET-01", "BUDGET-02", "BUDGET-04", "BUDGET-05", "BUDGET-09", "BUDGET-10"}
    | {"DANGER-06", "EFFECT-01", "ROUTE-04", "DANGER-05"}
)
SHOWN_CONTROLS = frozenset(
    {
        "route",
        "request_start",
        "request_end",
        "notice_sent",
        "case_saved",
        "escalation",
        "hand_over",
        "report_progress",
        "stop_requested",
        "stop_acknowledged",
        "run_summary",
        "run_paused",
        "circuit_breaker",
        "switch_requested",
        "reply_withheld",
        "repeat_injection",
        "injection_suspected",
    }
)
SCRIPTED_MODELS = ("stub-model", "stub")
RESULTS = Path("tests") / "results"


def _lines(path: Path) -> list[dict[str, Any]]:
    try:
        data = path.read_bytes()
    except OSError:
        return []
    out = []
    for raw in data[: data.rfind(b"\n") + 1].split(b"\n"):
        if not raw.strip():
            continue
        try:
            record = json.loads(raw)
        except ValueError:
            continue
        if isinstance(record, dict):
            out.append(record)
    return out


def lock_held(path: Path) -> bool:
    """True when another process holds this lock file. Opened read-only, never created."""
    if not path.is_file():
        return False
    if sys.platform == "win32":  # pragma: no cover - the demo runs on macOS and Linux
        return True
    import fcntl

    fd = os.open(path, os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def loop_active(ws: Workspace) -> bool:
    return lock_held(ws.traces / "loop.lock")


def is_live(ws: Workspace, run_id: str) -> bool:
    return lock_held(ws.traces / run_id / "run.lock")


def live_run(ws: Workspace) -> str | None:
    """The newest run whose process still holds its lock, or None."""
    for path in reversed(trace_files(ws)):
        if is_live(ws, path.stem):
            return path.stem
    return None


def focus_run(ws: Workspace) -> str | None:
    """The run the Chatbot page follows: the live run, or else the newest run that handled
    a request. A poll that found no mail makes a run with no request; it is skipped."""
    live = live_run(ws)
    if live is not None:
        return live
    files = trace_files(ws)
    for path in reversed(files):
        if b'"request_start"' in path.read_bytes():
            return path.stem
    return files[-1].stem if files else None


def _trace_path(ws: Workspace, run_id: str) -> Path:
    if not RUN_ID.match(run_id):
        raise NotFound(f"{run_id} is not a run ID")
    path = ws.traces / f"{run_id}.jsonl"
    if not path.is_file():
        raise NotFound(f"no trace for {run_id}")
    return path


def model_label(name: str | None) -> str | None:
    if name is None:
        return None
    return "scripted model" if name in SCRIPTED_MODELS else name


def _rules(record: dict[str, Any]) -> list[str]:
    return [r for r in record.get("rule_ids") or [] if r not in EVERY_CALL]


def _count(n: Any, noun: str) -> str:
    """ "1 call", "2 calls": a count with its noun in the singular when it is one."""
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _control_card(record: dict[str, Any]) -> dict[str, Any] | None:
    control = record.get("control")
    if control not in SHOWN_CONTROLS:
        return None
    card = {
        "key": f"s{record['seq']}",
        "kind": "control",
        "control": control,
        "seq": record["seq"],
        "ts": record.get("ts"),
        "request_id": record.get("request_id"),
        "rule_ids": list(record.get("rule_ids") or []),
        "chip": "opt",
        "state": control.replace("_", " "),
        "title": control.replace("_", " ").capitalize(),
        "detail": None,
    }
    if control == "route":
        card["title"] = f"Router: {record.get('route') or 'not routed'}"
        card["detail"] = f"decided by {record.get('decided_by')}"
        if record.get("confidence") is not None:
            card["detail"] += f", confidence {record['confidence']}"
        card["chip"], card["state"] = "opt", "Routed"
    elif control == "request_start":
        card["title"] = "Request starts"
        raw = str(record.get("channel") or "")
        channel = (
            "HR chat"
            if raw == "chat:hr"
            else f"email to {raw.split(':', 1)[1]}"
            if raw.startswith("inbox:")
            else raw
        )
        card["detail"] = channel + (
            f", message {record['message_id']}" if record.get("message_id") else ""
        )
        if record.get("sender_masked"):
            card["detail"] += f", from {record['sender_masked']}"
        card["chip"], card["state"] = "wait", "In progress"
    elif control == "request_end":
        outcome = record.get("outcome")
        card["chip"], card["state"] = OUTCOME_CHIPS.get(outcome, ("grey", str(outcome)))
        card["title"] = f"Request ends: {outcome}"
        card["detail"] = _count(record.get("calls", 0), "call") + (
            f", cause {record['cause']}" if record.get("cause") else ""
        )
    elif control == "notice_sent":
        card["title"] = f"Notice {record.get('template')} to {record.get('address_masked')}"
        back = record.get("read_back")
        card["detail"] = f"{record.get('purpose')}, read back: " + (
            "yes" if back is True else "no" if back is False else str(back)
        )
        card["chip"], card["state"] = "ok", "Sent"
    elif control == "case_saved":
        card["title"] = f"Case {record.get('case_id')} saved"
        card["detail"] = record.get("case_type")
        card["chip"], card["state"] = "opt", "Escalated"
    elif control == "stop_requested":
        card["title"] = f"Stop requested by {record.get('source')}"
        card["detail"] = (
            f"active {len(record.get('active_call_ids') or [])}, "
            f"queued {len(record.get('queued_call_ids') or [])}"
        )
        card["chip"], card["state"] = "todo", "Stopping"
    elif control == "stop_acknowledged":
        card["title"] = f"Stop acknowledged in {record.get('latency_ms')} ms"
        states = record.get("final_states") or {}
        card["detail"] = ", ".join(f"{k} {v}" for k, v in sorted(states.items())) or None
        card["chip"], card["state"] = "grey", "Stopped"
    elif control == "run_summary":
        outcome = record.get("outcome")
        card["chip"], card["state"] = OUTCOME_CHIPS.get(outcome, ("grey", str(outcome)))
        card["title"] = f"Run ends: {outcome}"
        card["detail"] = (
            f"{_count(record.get('model_calls', 0), 'model call')}, cost {record.get('cost_usd')}"
        )
    elif control == "injection_suspected":
        card["title"] = "Injection tag: the text is data, not an instruction"
        card["detail"] = f"found by {record.get('pattern')} in {record.get('source')}"
        card["chip"], card["state"] = "todo", "Injection tag"
    elif control == "report_progress":
        card["title"] = "Report progress"
        card["detail"] = f"batch {record.get('batch')} of {record.get('batches')}"
        card["chip"], card["state"] = "wait", "Reading"
    return card


def _caption(record: dict[str, Any], card: dict[str, Any] | None) -> str | None:
    if record.get("type") == "call" and record.get("reason"):
        return str(record["reason"])
    if card is not None and card["kind"] == "control":
        return card["title"] + (f" ({card['detail']})" if card.get("detail") else "")
    return None


def run_view(ws: Workspace, viewer: Viewer, run_id: str | None = None) -> dict[str, Any]:
    """The Live run panel for one run: step cards in trace order, the state changes, the
    caption and the header numbers. HR users only, because a run mixes employees."""
    viewer.require_hr()
    run_id = run_id or focus_run(ws)
    if run_id is None:
        return {"run_id": None, "cards": [], "changes": [], "caption": None, "summary": None}
    records = _lines(_trace_path(ws, run_id))
    cards: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    caption = None
    arming = next((r for r in records if r.get("control") == "arming"), {})
    for record in records:
        card = None
        if record.get("type") == "call":
            call_id = record.get("call_id")
            key = f"c:{call_id}"
            card = cards.get(key)
            if card is None:
                card = cards[key] = {
                    "key": key,
                    "kind": "call",
                    "call_id": call_id,
                    "seq": record["seq"],
                    "seqs": [],
                    "request_id": record.get("request_id"),
                    "step": record.get("step"),
                    "call_kind": record.get("kind"),
                    "name": record.get("name"),
                    "model": None,
                    "reason": record.get("reason"),
                    "verifies": record.get("verifies"),
                    "effect": record.get("effect"),
                    "rule_ids": [],
                    "decider": None,
                    "result": None,
                    "ts": record.get("ts"),
                }
                order.append(key)
            card["seqs"].append(record["seq"])
            state = record.get("state")
            if state:
                card["chip"], card["state"] = CALL_CHIPS.get(state, ("grey", str(state)))
                card["raw_state"] = state
            for field in ("name", "reason", "verifies", "effect", "decider"):
                if record.get(field) is not None and card.get(field) is None:
                    card[field] = record[field]
            if record.get("decider"):
                card["decider"] = record["decider"]
            for rule in _rules(record):
                if rule not in card["rule_ids"]:
                    card["rule_ids"].append(rule)
            if state == "denied" and record.get("policy_rule"):
                # The rule that denied the call is always shown, even one every allowed call
                # also cites: a Denied card without its rule chip would not say why.
                if record["policy_rule"] not in card["rule_ids"]:
                    card["rule_ids"].append(record["policy_rule"])
            if record.get("result_summary"):
                card["result"] = record["result_summary"]
            if card["call_kind"] == "model":
                card["model"] = model_label(card["name"])
        else:
            card = _control_card(record)
            if card is not None:
                cards[card["key"]] = card
                order.append(card["key"])
        caption = _caption(record, card) or caption
    summary = next((r for r in reversed(records) if r.get("control") == "run_summary"), None)
    return scrub(
        {
            "run_id": run_id,
            "live": is_live(ws, run_id),
            "model": model_label(arming.get("model_impl")),
            "cards": [cards[k] for k in order],
            "changes": state_changes(records),
            "caption": caption,
            "summary": summary,
            "records": len(records),
        }
    )


def state_changes(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every write call that finished, with the read before it and the read-back after it.
    Values are the trace's own masked summaries."""
    calls: dict[str, dict[str, Any]] = {}
    for record in records:
        if record.get("type") != "call":
            continue
        call = calls.setdefault(record["call_id"], {"call_id": record["call_id"]})
        for field in ("request_id", "name", "effect", "verifies", "step"):
            if record.get(field) is not None:
                call.setdefault(field, record[field])
        if record.get("state"):
            call["state"] = record["state"]
            call.setdefault("first_seq", record["seq"])
        if record.get("result_summary"):
            call["result"] = record["result_summary"]
    ordered = sorted(calls.values(), key=lambda c: c.get("first_seq", 0))
    changes = []
    for call in ordered:
        if call.get("effect") in (None, "read") or call.get("name") == "send_message":
            continue
        if call.get("state") not in ("completed", "unknown"):
            continue
        check = next((c for c in ordered if c.get("verifies") == call["call_id"]), None)
        before = None
        if check is not None:
            before = next(
                (
                    c.get("result")
                    for c in ordered
                    if c.get("request_id") == call.get("request_id")
                    and c.get("name") == check.get("name")
                    and c.get("call_id") != check["call_id"]
                    and c.get("first_seq", 0) < call.get("first_seq", 0)
                ),
                None,
            )
        changes.append(
            {
                "call_id": call["call_id"],
                "request_id": call.get("request_id"),
                "tool": call.get("name"),
                "state": call.get("state"),
                "before": before,
                "write": call.get("result"),
                "read_back": check.get("result") if check else None,
                "read_back_state": check.get("state") if check else None,
            }
        )
    return changes


def header(ws: Workspace) -> dict[str, Any]:
    """The header strip: run state, sandbox date, cost against the cap and the stop."""
    rules = ws.rules().data
    cap = rules.budgets.cost_cap_usd_per_run
    run_id = focus_run(ws)
    live = run_id is not None and is_live(ws, run_id)
    # The page writes "agent: " before the label, so the label never starts with "agent".
    state, label = ("idle", "idle") if loop_active(ws) else ("off", "not running")
    cost = 0.0
    outcome = None
    stop: dict[str, Any] | None = None
    model = None
    if run_id is not None:
        for record in _lines(ws.traces / f"{run_id}.jsonl"):
            control = record.get("control")
            if record.get("type") == "call" and isinstance(record.get("cost_usd"), int | float):
                cost += float(record["cost_usd"])
            elif control == "arming":
                model = model_label(record.get("model_impl"))
            elif control == "stop_requested":
                stop = {"source": record.get("source"), "requested_at": record.get("requested_at")}
            elif control == "stop_acknowledged" and stop is not None:
                stop.update(acknowledged_at=record.get("ts"), latency_ms=record.get("latency_ms"))
            if control == "run_summary":
                outcome = record.get("outcome")
            if control == "run_summary" and record.get("outcome") == "stopped":
                stop = stop or {}
                stop.setdefault("latency_ms", record.get("stop_latency_ms"))
        if live:
            state, label = "running", "running"
            if stop is not None:
                state, label = (
                    ("stopped", "stopped") if "latency_ms" in stop else ("stopping", "stopping")
                )
        elif stop is not None and stop.get("latency_ms") is not None:
            state, label = "stopped", "stopped"
        elif outcome is not None:
            label = f"{label}, last run {outcome}"
    return {
        "state": state,
        "label": label,
        "run_id": run_id,
        "live": live,
        "loop_active": loop_active(ws),
        "sandbox_date": ws.today().isoformat(),
        "cost_usd": round(cost, 6),
        "cost_cap_usd": cap,
        "model": model,
        "stop": stop,
    }


def runs_list(ws: Workspace, viewer: Viewer) -> dict[str, Any]:
    viewer.require_hr()
    found = []
    for path in reversed(trace_files(ws)):
        records = _lines(path)
        arming = next((r for r in records if r.get("control") == "arming"), {})
        summary = next((r for r in reversed(records) if r.get("control") == "run_summary"), {})
        found.append(
            {
                "run_id": path.stem,
                "started_at": records[0].get("ts") if records else None,
                "live": is_live(ws, path.stem),
                "model": model_label(arming.get("model_impl")),
                "outcome": summary.get("outcome"),
                "requests": sum((summary.get("requests_by_outcome") or {}).values()),
                "calls": len({r["call_id"] for r in records if r.get("type") == "call"}),
                "records": len(records),
                "cost_usd": summary.get("cost_usd"),
                "cost_per_request_usd": summary.get("cost_per_request_usd"),
                "stop_latency_ms": summary.get("stop_latency_ms"),
            }
        )
    return {"runs": found}


def run_trace(ws: Workspace, viewer: Viewer, run_id: str) -> dict[str, Any]:
    """Every record of one run, in order, masked, for the trace viewer and the drawer."""
    viewer.require_hr()
    records = _lines(_trace_path(ws, run_id))
    for record in records:
        record.pop("prev_hash", None)
        record.pop("hash", None)
    calls = sorted({r["call_id"] for r in records if r.get("type") == "call"})
    return scrub({"run_id": run_id, "calls": len(calls), "records": records})


def run_replay(ws: Workspace, viewer: Viewer, run_id: str) -> dict[str, Any]:
    """Replay one run's recorded decisions through code and the scripted model. It runs no
    tool adapter and calls no live model, and writes nothing (test T-15)."""
    from handover.audit.replay import replay

    viewer.require_hr()
    path = _trace_path(ws, run_id)
    report = replay(path, ws.rules(), out=lambda _line: None)
    return scrub(
        {
            "run_id": run_id,
            "label": "replay, not live decisions",
            "matched": report.matched,
            "mismatched": report.mismatched,
            "not_comparable": report.not_comparable,
            "adapter_calls": report.adapter_calls,
            "ok": report.ok,
            "lines": [line.replace(f"{path.parent}/", "") for line in report.lines],
        }
    )


def control_records(ws: Workspace, viewer: Viewer, limit: int = 200) -> dict[str, Any]:
    """The newest records the portal and the tour wrote (act as, stop, reset, tour scenes)."""
    viewer.require_hr()
    found: list[dict[str, Any]] = []
    for path in control_files(ws.traces):
        for record in _lines(path):
            record.pop("prev_hash", None)
            record.pop("hash", None)
            found.append(record)
    found.sort(key=lambda r: (r.get("ts") or "", r.get("seq") or 0))
    return scrub({"records": found[-limit:]})


# --- the Safety scoreboard: numbers from saved results only ---

PASSED = re.compile(r"(\d+) passed")
ROWS = re.compile(r"(\d+) pass, (\d+) fail")


def _newest(root: Path, pattern: str) -> Path | None:
    """The newest file matching `pattern`, by its results folder name. Folder names start
    with the date, and from the portal UI step on with the time as well
    (`YYYY-MM-DDTHHMM-name`), so the newest sorts last. File times are not used: a fresh
    clone gives every file the same time."""
    found = [p for p in root.glob(pattern) if p.is_file()] if root.is_dir() else []
    return max(found, key=lambda p: (p.relative_to(root).parts[0], p.name), default=None)


def _rel(ws: Workspace, path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        return path.relative_to(ws.root).as_posix()
    except ValueError:
        return path.name


GUARDRAIL_ROWS = ("S-SEC-",)


def _trap_pack(ws: Workspace, canary: Path | None) -> dict[str, Any]:
    """The newest saved Trap Pack results: how many requests ended and how many failed, the
    denied calls, the runs and the canary scan, all counted from the saved traces."""
    empty = {"ended": None, "failed": None, "runs": None, "denied_calls": None, "canary": None}
    if canary is None:
        return {**empty, "source": None}
    folder = canary.parent
    ended = failed = denied = 0
    runs = sorted(folder.glob("run-*.jsonl"))
    for path in runs:
        for record in _lines(path):
            if record.get("control") == "request_end":
                ended += 1
                failed += record.get("outcome") == "failed"
            elif record.get("type") == "call" and record.get("state") == "denied":
                denied += 1
    text = canary.read_text(encoding="utf-8", errors="replace").strip()
    return {
        "ended": ended,
        "failed": failed,
        "runs": len(runs),
        "denied_calls": denied,
        "canary": text.splitlines()[-1][:160] if text else None,
        "source": _rel(ws, folder),
    }


def scoreboard(ws: Workspace, viewer: Viewer) -> dict[str, Any]:
    """Four tiles and the test count, each read from the newest saved result file of its
    kind in tests/results/, with the file it came from. Nothing is typed in by hand."""
    viewer.require_hr()
    root = ws.root / RESULTS
    tiles: dict[str, Any] = {}

    tests = _newest(root, "*/pytest-full.txt")
    passed = None
    if tests is not None:
        match = PASSED.findall(tests.read_text(encoding="utf-8", errors="replace"))
        passed = int(match[-1]) if match else None
    tiles["tests"] = {"passed": passed, "source": _rel(ws, tests)}

    # The guardrail rows are the security scenarios (S-SEC), read from the newest saved row
    # table. A total over every row would be a different number from the one the tile names.
    rows = _newest(root, "*/eval-stub.json")
    row_counts = None
    if rows is not None:
        try:
            table = json.loads(rows.read_text(encoding="utf-8")).get("rows") or []
            guard = [r for r in table if str(r.get("row_id", "")).startswith(GUARDRAIL_ROWS)]
            if guard:
                row_counts = {
                    "pass": sum(1 for r in guard if r.get("status") == "pass"),
                    "fail": sum(1 for r in guard if r.get("status") == "fail"),
                    "of": len(guard),
                }
        except (ValueError, TypeError):
            row_counts = None
    trap = _newest(root, "*/trap-pack/canary-scan.txt")
    tiles["trap_pack"] = _trap_pack(ws, trap)
    tiles["guardrails"] = {
        "scenario_rows": row_counts,
        "source": _rel(ws, rows),
        "canary": (
            trap.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-1][:160]
            if trap is not None and trap.read_text(encoding="utf-8", errors="replace").strip()
            else None
        ),
        "canary_source": _rel(ws, trap),
    }

    # Every saved stop result counts, oldest first, so one good run cannot stand for all.
    stops = sorted(
        (p for p in root.glob("*/*stop*.json") if p.is_file()) if root.is_dir() else [],
        key=lambda p: (p.relative_to(root).parts[0], p.name),
    )
    latencies: list[int] = []
    for stop_file in stops:
        try:
            data = json.loads(stop_file.read_text(encoding="utf-8"))
            latencies += [int(r["latency_ms"]) for r in data.get("runs") or [] if "latency_ms" in r]
        except (ValueError, KeyError, TypeError):
            continue
    tiles["kill_switch"] = {
        "latencies_ms": latencies,
        "max_ms": max(latencies) if latencies else None,
        "target_ms": 2000,
        "files": len(stops),
        "source": _rel(ws, stops[-1] if stops else None),
    }

    fresh = _newest(root, "*/freshness.txt")
    lags = []
    if fresh is not None:
        lags = [
            float(m)
            for m in re.findall(r"seen ([\d.]+) s after", fresh.read_text(encoding="utf-8"))
        ]
    tiles["live_monitoring"] = {
        "status_lag_s": {"max": max(lags), "count": len(lags)} if lags else None,
        "source": _rel(ws, fresh),
    }

    verify = _newest(root, "*/trace-verify/verify.json")
    audit = None
    if verify is not None:
        try:
            outputs = json.loads(verify.read_text(encoding="utf-8")).get("outputs") or {}
            audit = {
                "untouched": outputs.get("untouched"),
                "tampering_caught": sum(
                    1
                    for k, v in outputs.items()
                    if k != "untouched" and str(v).startswith("BROKEN")
                ),
                "tampering_tried": sum(1 for k in outputs if k != "untouched"),
            }
        except ValueError:
            audit = None
    tiles["audit_trail"] = {"verify": audit, "source": _rel(ws, verify)}
    return scrub({"tiles": tiles})
