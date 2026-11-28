"""Cases (decision 31): shortfalls, dangerous actions and meetings with no slot.

A case card shows the type, who has it, the status, the options and the linked request.
A case stays In discussion until a person resolves it. Only chosen detail fields are
shown: counts, dates, options and IDs, never free text from the request.
"""

import json
from pathlib import Path
from typing import Any

from hr_steward.portal.requests import request_href
from hr_steward.portal.viewer import Viewer, assignees
from hr_steward.portal.workspace import Workspace

DETAIL_FIELDS = (
    "reason",
    "leave_type",
    "start_date",
    "end_date",
    "working_days",
    "counted_days",
    "remaining_days",
    "shortfall_days",
    "changes_balance",
    "team_id",
    "window",
    "duration_minutes",
    "unavailable",
    "free_gaps",
    "action_class",
    "trigger",
)


def _files(ws: Workspace) -> list[Path]:
    folder = ws.outputs / "cases"
    return sorted(folder.glob("*/CASE-*.json")) if folder.is_dir() else []


def _load(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("case_id") else None


def card(ws: Workspace, data: dict[str, Any]) -> dict[str, Any]:
    detail = data.get("detail") if isinstance(data.get("detail"), dict) else {}
    is_open = data.get("status", "open") == "open"
    request_id = data.get("request_id")
    return {
        "case_id": data["case_id"],
        "case_type": data.get("case_type"),
        "request_id": request_id,
        "requester": (data.get("requester") or {}).get("employee_id"),
        "assigned_to": assignees(ws, data.get("assigned_to")),
        "status": "open" if is_open else "closed",
        "status_label": "In discussion" if is_open else "Resolved",
        "chip": "blue" if is_open else "grey",
        "options": [str(o) for o in detail.get("options") or []],
        "detail": {k: detail[k] for k in DETAIL_FIELDS if k in detail},
        "rule_ids": list(data.get("rule_ids") or []),
        "created_at": data.get("created_at"),
        "request": {"href": request_href(request_id)} if request_id else None,
    }


def all_cards(ws: Workspace) -> list[dict[str, Any]]:
    cards = [card(ws, d) for d in (_load(p) for p in _files(ws)) if d is not None]
    cards.sort(key=lambda c: (c["created_at"] or "", c["case_id"]), reverse=True)
    return cards


def case_card(ws: Workspace, case_id: str) -> dict[str, Any] | None:
    """One case by its ID. The caller has already checked the viewer may see its request."""
    for path in _files(ws):
        if path.stem == case_id:
            data = _load(path)
            return card(ws, data) if data is not None else None
    return None


def cases_page(ws: Workspace, viewer: Viewer) -> dict[str, Any]:
    """HR sees every case; an employee sees the cases of their own requests."""
    cards = [c for c in all_cards(ws) if viewer.is_hr or c["requester"] == viewer.employee_id]
    return {"cases": cards}
