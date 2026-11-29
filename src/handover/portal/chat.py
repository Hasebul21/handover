"""The Chatbot page's read side, for HR users: each chat session with its requests, their
status, and the fixed-template replies the agent wrote to the outbox."""

import json
from typing import Any

from handover.portal.mask import scrub
from handover.portal.requests import all_visible
from handover.portal.viewer import Viewer
from handover.portal.workspace import Workspace


def _replies(ws: Workspace) -> dict[str, list[dict[str, Any]]]:
    folder = ws.mailbox / "outbox"
    found: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or not data.get("request_id"):
            continue
        found.setdefault(data["request_id"], []).append(
            {
                "kind": data.get("kind"),
                "template_id": data.get("template_id"),
                "subject": data.get("subject"),
                "body": data.get("body"),
                "created_at": data.get("created_at"),
            }
        )
    return found


def chat_page(ws: Workspace, viewer: Viewer) -> dict[str, Any]:
    viewer.require_hr()
    replies = _replies(ws)
    sessions: dict[str, dict[str, Any]] = {}
    for info, row in reversed(all_visible(ws, viewer)):
        if row["channel"] != "chat:hr":
            continue
        key = str((info.start or {}).get("message_key") or info.request_id)
        session_id = key.split(":", 1)[0]
        session = sessions.setdefault(
            session_id, {"session_id": session_id, "hr_user": row["submitted_by"], "turns": []}
        )
        session["turns"].append(
            {
                "request_id": info.request_id,
                "route": row["route"],
                "status": row["status"],
                "status_label": row["status_label"],
                "chip": row["chip"],
                "started_at": row["started_at"],
                # Only the reply to the HR user: invites and notices to other people are
                # in the Outbox panel, and repeating them here showed one text five times.
                "replies": scrub(
                    [r for r in replies.get(info.request_id, []) if r["kind"] == "reply"]
                ),
            }
        )
    return {"sessions": list(sessions.values())}
