"""The Reports page (decision 31), for HR users: the list by month with status, trigger and
counts, a report opened inline (summary tiles, a row per employee, the needs-HR-review
list and the footer), the Markdown and CSV downloads, and the progress of a running report.
"""

import json
from pathlib import Path
from typing import Any

from hr_steward.portal.requests import request_href
from hr_steward.portal.viewer import NotFound, Viewer, check_month
from hr_steward.portal.workspace import Workspace, rows

STATUS = {
    "running": ("In progress", "amber"),
    "ready": ("Ready", "green"),
    "failed": ("Failed", "red"),
    "cancelled": ("Cancelled", "grey"),
}
FORMATS = {"md": ("md_path", "text/markdown"), "csv": ("csv_path", "text/csv")}
COLUMNS = (
    "report_id, month, run_id, request_id, status, trigger, requested_by, md_path, csv_path, "
    "totals, flags, summary, partial, started_at, finished_at"
)


def _rows(ws: Workspace, month: str | None = None) -> list[dict[str, Any]]:
    where, args = ("WHERE month = ?", (month,)) if month else ("", ())
    with ws.state() as conn:
        return rows(
            conn,
            f"SELECT {COLUMNS} FROM reports {where} ORDER BY month DESC, report_id DESC",
            *args,
        )


def _json(text: str | None) -> Any:
    return json.loads(text) if text else None


def _view(row: dict[str, Any]) -> dict[str, Any]:
    label, chip = STATUS[row["status"]]
    return {
        "month": row["month"],
        "status": row["status"],
        "status_label": label,
        "chip": chip,
        "trigger": row["trigger"],
        "auto": row["trigger"] == "auto",
        "requested_by": row["requested_by"],
        "totals": _json(row["totals"]) or {},
        "flags": _json(row["flags"]) or {},
        "partial": bool(row["partial"]),
        "run_id": row["run_id"],
        "request_id": row["request_id"],
        "request": {"href": request_href(row["request_id"])},
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


def reports_list(ws: Workspace, viewer: Viewer) -> dict[str, Any]:
    viewer.require_hr()
    return {"reports": [_view(r) for r in _rows(ws)]}


def _chosen(ws: Workspace, month: str) -> dict[str, Any]:
    found = _rows(ws, check_month(month))
    ready = [r for r in found if r["status"] == "ready"]
    if not (ready or found):
        raise NotFound(f"no report for {month}")
    return (ready or found)[0]


def _file(ws: Workspace, row: dict[str, Any], key: str) -> Path:
    """The saved file, only when it sits under outputs/reports/ (REPORT-07)."""
    if not row.get(key):
        raise NotFound("the report has no saved file")
    path = (ws.root / row[key]).resolve()
    folder = (ws.outputs / "reports").resolve()
    if folder not in path.parents or not path.is_file():
        raise NotFound("the report file is not under outputs/reports/")
    return path


def _footer(ws: Workspace, row: dict[str, Any]) -> list[str]:
    try:
        text = _file(ws, row, "md_path").read_text(encoding="utf-8")
    except NotFound:
        return []
    _, _, tail = text.partition("\n## Footer\n")
    return [line[2:] for line in tail.splitlines() if line.startswith("- ")]


def open_report(ws: Workspace, viewer: Viewer, month: str) -> dict[str, Any]:
    viewer.require_hr()
    row = _chosen(ws, month)
    summary = _json(row["summary"]) or {}
    return {
        **_view(row),
        "period": {"start": summary.get("period_start"), "end": summary.get("period_end")},
        "tiles": summary.get("totals") or _json(row["totals"]) or {},
        "employees": summary.get("employees") or [],
        "review": summary.get("review") or [],
        "skipped": summary.get("skipped") or [],
        "flag_lines": summary.get("flags") or [],
        "footer": _footer(ws, row),
        "downloads": {fmt: f"/api/portal/reports/{row['month']}/download/{fmt}" for fmt in FORMATS},
    }


def report_download(ws: Workspace, viewer: Viewer, month: str, fmt: str) -> dict[str, Any]:
    viewer.require_hr()
    if fmt not in FORMATS:
        raise NotFound(f"no download format {fmt!r}: use md or csv")
    key, media_type = FORMATS[fmt]
    path = _file(ws, _chosen(ws, month), key)
    return {"filename": path.name, "media_type": media_type, "text": path.read_text("utf-8")}


def report_progress(ws: Workspace, viewer: Viewer) -> dict[str, Any]:
    """The running report's progress by batch of 5 reads, and the run a Stop would stop."""
    viewer.require_hr()
    found = _rows(ws)
    running = next((r for r in found if r["status"] == "running"), None)
    if running is None:
        return {"running": None, "last": _view(found[0]) if found else None}
    progress = {"batch": 0, "batches": None, "reads_done": 0, "reads_total": None}
    path = ws.traces / f"{running['run_id']}.jsonl"
    data = path.read_bytes() if path.is_file() else b""
    for raw in data[: data.rfind(b"\n") + 1].split(b"\n"):
        if b'"report_progress"' not in raw:
            continue
        record = json.loads(raw)
        if record.get("request_id") == running["request_id"]:
            progress = {k: record.get(k) for k in progress}
    total = progress["reads_total"]
    percent = round(100 * progress["reads_done"] / total) if total else 0
    return {
        "running": {
            **_view(running),
            **progress,
            "percent": percent,
            "stop": {"run_id": running["run_id"]},
        },
        "last": None,
    }
