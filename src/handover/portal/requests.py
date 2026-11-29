"""Requests: the route chip, the confidence, the status, the rule IDs, the timeline and the
trace link (decisions 30 and 31).

The agent table `requests` is never filled, so the request list is built from what the loop
already records: the `route`, `request_start`, `case_saved` and `request_end` control
records in the traces, joined with the status timeline in `request_status_events`. A trace
file is parsed again only when it changes. A torn last line, from a run still writing, is
skipped until it is complete.
"""

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from handover.agent.daily_summary import CHANNEL as SUMMARY_CHANNEL
from handover.agent.reconcile_store import CHANNEL as RECONCILE_CHANNEL
from handover.agent.status import LABELS, status_for
from handover.policy import contract
from handover.portal.mask import scrub
from handover.portal.viewer import BadQuery, NotFound, Viewer, scoped
from handover.portal.workspace import Workspace, rows

# Decision 30: the chip colour of each portal status.
CHIPS = {
    "in_progress": "amber",
    "approved": "green",
    "updated": "green",
    "partly_updated": "green",
    "ready": "green",
    "waiting_for_hr": "amber",
    "booked": "green",
    "rejected": "red",
    "in_discussion": "blue",
    "waiting_for_sender": "grey",
    "failed": "red",
    "cancelled": "grey",
}
# What a request page may show of its `request_end` record: IDs, dates, counts and names
# of fields, never a value.
END_FIELDS = (
    "outcome",
    "rule_ids",
    "partial",
    "held_fields",
    "updated_fields",
    "leave_type",
    "start_date",
    "end_date",
    "working_days",
    "counted_days",
    "report_month",
    "report_trigger",
    "report_partial",
    "proposal_id",
    "slots",
    "case_type",
    "write",
    "cause",
)
WATCHED = ("route", "request_start", "case_saved", "request_end", "scope")


def request_href(request_id: str) -> str:
    return f"/api/portal/requests/{request_id}"


def trace_href(request_id: str) -> str:
    return f"/api/portal/requests/{request_id}/trace"


@dataclass
class RequestInfo:
    request_id: str
    run_ids: list[str] = field(default_factory=list)
    route: dict[str, Any] | None = None
    start: dict[str, Any] | None = None
    end: dict[str, Any] | None = None
    scope_employee: str | None = None
    cost_usd: float = 0.0
    model_calls: int = 0

    @property
    def employee_id(self) -> str | None:
        if self.end and self.end.get("employee_id"):
            return self.end["employee_id"]
        return self.scope_employee or self.submitted_by

    @property
    def submitted_by(self) -> str | None:
        return (self.start or {}).get("submitted_by")

    @property
    def owners(self) -> set[str]:
        return {o for o in (self.employee_id, self.submitted_by) if o}

    @property
    def route_label(self) -> str | None:
        return (
            (self.end or {}).get("route")
            or (self.route or {}).get("route")
            or (self.start or {}).get("route")
        )


_PARSED: dict[Path, tuple[tuple[int, int], list[dict[str, Any]]]] = {}


def _records(path: Path) -> list[dict[str, Any]]:
    """The watched control records of one trace file, parsed once per change."""
    try:
        stat = path.stat()
    except OSError:
        return []
    key = (stat.st_mtime_ns, stat.st_size)
    cached = _PARSED.get(path)
    if cached is not None and cached[0] == key:
        return cached[1]
    found = []
    data = path.read_bytes()
    for raw in data[: data.rfind(b"\n") + 1].split(b"\n"):
        if b'"control"' not in raw and b'"cost_usd"' not in raw:
            continue
        try:
            record = json.loads(raw)
        except ValueError:
            continue
        if isinstance(record, dict) and (
            record.get("control") in WATCHED or _model_cost(record) is not None
        ):
            found.append(record)
    _PARSED[path] = (key, found)
    return found


def _model_cost(record: dict[str, Any]) -> float | None:
    """The cost of a finished model call, or None for any other record."""
    cost = record.get("cost_usd")
    if record.get("type") != "call" or not isinstance(cost, int | float):
        return None
    return float(cost)


def trace_files(ws: Workspace) -> list[Path]:
    return sorted(ws.traces.glob("run-*.jsonl")) if ws.traces.is_dir() else []


def index(ws: Workspace) -> dict[str, RequestInfo]:
    """Every request the traces hold, in the order they started."""
    found: dict[str, RequestInfo] = {}
    for path in trace_files(ws):
        for record in _records(path):
            request_id = record.get("request_id")
            if not isinstance(request_id, str):
                continue
            info = found.setdefault(request_id, RequestInfo(request_id))
            run_id = record.get("run_id")
            if run_id and run_id not in info.run_ids:
                info.run_ids.append(run_id)
            cost = _model_cost(record)
            if cost is not None:
                info.cost_usd += cost
                info.model_calls += 1
                continue
            control = record["control"]
            if control == "route":
                info.route = record
            elif control == "request_start":
                info.start = info.start or record
            elif control == "request_end":
                info.end = record
            elif control == "scope" and record.get("kind") == "employee":
                info.scope_employee = info.scope_employee or record.get("value")
    # The loop's own work is not a request from a person: the nightly check (RECON-01), a
    # reminder to HR about a waiting case (LEAVE-09) and the daily summary to HR. None has a row
    # on the Requests page or a count on the Dashboard. The nightly check's run and trace stay on
    # the Safety page, and the cases it opens are on the Cases page.
    return {
        request_id: info
        for request_id, info in found.items()
        if not (info.start and info.start.get("channel") in (RECONCILE_CHANNEL, SUMMARY_CHANNEL))
        and not (info.start or {}).get("case_reminder")
    }


def timelines(ws: Workspace) -> dict[str, list[dict[str, Any]]]:
    with ws.state() as conn:
        events = rows(
            conn,
            "SELECT rowid AS number, request_id, seq, status, label, rule_id, case_id, "
            "assigned_to, ts FROM request_status_events ORDER BY rowid",
        )
    found: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        found.setdefault(event["request_id"], []).append(event_view(event))
    return found


def event_view(event: dict[str, Any]) -> dict[str, Any]:
    assigned = event.get("assigned_to")
    return {
        "number": event.get("number"),
        "seq": event["seq"],
        "status": event["status"],
        "label": event["label"],
        "chip": CHIPS[event["status"]],
        "rule_id": event["rule_id"],
        "case_id": event["case_id"],
        "assigned_to": [a for a in assigned.split(",") if a] if assigned else [],
        "ts": event["ts"],
    }


def summary(info: RequestInfo, timeline: list[dict[str, Any]]) -> dict[str, Any]:
    end = info.end or {}
    route_record = info.route or {}
    start = info.start or {}
    if timeline:
        status = timeline[-1]["status"]
    elif end:
        status = status_for(
            end["outcome"],
            end.get("route"),
            partial=bool(end.get("partial")),
            booked=bool(end.get("booked")),
        )
    else:
        status = "in_progress"
    last = timeline[-1] if timeline else {}
    rule_ids = list(end.get("rule_ids") or [])
    held = list(end.get("held_fields") or [])
    note = f"held: {', '.join(held)}" if status == "partly_updated" and held else None
    return {
        "request_id": info.request_id,
        "route": info.route_label,
        "confidence": route_record.get("confidence", start.get("confidence")),
        "decided_by": route_record.get("decided_by", start.get("route_decided_by")),
        "channel": start.get("channel") or route_record.get("channel"),
        "employee_id": info.employee_id,
        "submitted_by": info.submitted_by,
        "status": status,
        "status_label": LABELS[status],
        "chip": CHIPS[status],
        "note": note,
        "outcome": end.get("outcome"),
        "rule_id": last.get("rule_id") or (rule_ids[0] if rule_ids else None),
        "rule_ids": rule_ids,
        "held_fields": held,
        "case_id": last.get("case_id"),
        "assigned_to": last.get("assigned_to") or [],
        "cost_usd": round(info.cost_usd, 6),
        "model_calls": info.model_calls,
        "started_at": start.get("ts") or route_record.get("ts"),
        "ended_at": end.get("ts"),
        "href": request_href(info.request_id),
        "trace": {
            "run_id": info.run_ids[-1] if info.run_ids else None,
            "href": trace_href(info.request_id),
        },
    }


def visible(viewer: Viewer, info: RequestInfo) -> bool:
    return viewer.is_hr or viewer.employee_id in info.owners


def all_visible(ws: Workspace, viewer: Viewer) -> list[tuple[RequestInfo, dict[str, Any]]]:
    lines = timelines(ws)
    out = []
    for info in index(ws).values():
        if visible(viewer, info):
            out.append((info, summary(info, lines.get(info.request_id, []))))
    out.sort(key=lambda pair: (pair[1]["started_at"] or "", pair[0].request_id), reverse=True)
    return out


def list_requests(
    ws: Workspace,
    viewer: Viewer,
    *,
    employee: str | None = None,
    type: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Requests with filters. An employee sees only their own; an HR user sees everyone."""
    if type is not None and type not in contract.ROUTE_LABELS:
        raise BadQuery(f"unknown request type {type!r}")
    if status is not None and status not in LABELS:
        raise BadQuery(f"unknown status {status!r}")
    employee = scoped(viewer, employee)
    out = []
    for info, row in all_visible(ws, viewer):
        if employee is not None and employee not in info.owners:
            continue
        if type is not None and row["route"] != type:
            continue
        if status is not None and row["status"] != status:
            continue
        out.append(row)
    return out


def _find(ws: Workspace, viewer: Viewer, request_id: str) -> RequestInfo:
    info = index(ws).get(request_id)
    if info is None or not visible(viewer, info):
        raise NotFound(f"no request {request_id}")
    return info


def get_request(ws: Workspace, viewer: Viewer, request_id: str) -> dict[str, Any]:
    """One request with its status timeline, its cases and its trace link."""
    from handover.portal.cases import case_card

    info = _find(ws, viewer, request_id)
    timeline = timelines(ws).get(request_id, [])
    detail = summary(info, timeline)
    end = info.end or {}
    case_ids = list(dict.fromkeys(e["case_id"] for e in timeline if e["case_id"]))
    detail.update(
        timeline=timeline,
        result={k: end[k] for k in END_FIELDS if k in end},
        cases=[c for c in (case_card(ws, i) for i in case_ids) if c is not None],
    )
    return detail


def request_trace(ws: Workspace, viewer: Viewer, request_id: str) -> dict[str, Any]:
    """The trace records of one request, from every run it appears in."""
    info = _find(ws, viewer, request_id)
    records = []
    for run_id in info.run_ids:
        path = ws.traces / f"{run_id}.jsonl"
        data = path.read_bytes() if path.is_file() else b""
        for raw in data[: data.rfind(b"\n") + 1].split(b"\n"):
            if request_id.encode() not in raw:
                continue
            try:
                record = json.loads(raw)
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("request_id") == request_id:
                records.append(record)
    return {"request_id": request_id, "runs": info.run_ids, "records": scrub(records)}


def by_status(pairs: list[tuple[RequestInfo, dict[str, Any]]]) -> dict[str, int]:
    return dict(sorted(Counter(row["status"] for _, row in pairs).items()))
