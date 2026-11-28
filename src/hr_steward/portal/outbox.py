"""The Outbox and cases panel's read side, for HR users: the newest notices the agent wrote
to the sandbox outbox, each with its template, a masked recipient, its request and the
allowlist result (EFFECT-02)."""

import json
from typing import Any

from hr_steward.portal.mask import scrub
from hr_steward.portal.viewer import Viewer
from hr_steward.portal.workspace import Workspace

LIMIT = 60


def mask_address(address: str | None) -> str | None:
    if not address or "@" not in address:
        return None
    local, domain = address.rsplit("@", 1)
    return f"{local[:1]}***@{domain}"


def outbox_page(ws: Workspace, viewer: Viewer, request_id: str | None = None) -> dict[str, Any]:
    viewer.require_hr()
    folder = ws.mailbox / "outbox"
    notices = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        if request_id is not None and data.get("request_id") != request_id:
            continue
        allow = data.get("allowlist") if isinstance(data.get("allowlist"), dict) else {}
        notices.append(
            {
                "kind": data.get("kind"),
                "template_id": data.get("template_id"),
                "to": mask_address(data.get("to")),
                "subject": data.get("subject"),
                "body": data.get("body"),
                "request_id": data.get("request_id"),
                "run_id": data.get("run_id"),
                "created_at": data.get("created_at"),
                "allowlist": allow.get("result"),
            }
        )
    notices.sort(key=lambda n: (n["created_at"] or "", n["request_id"] or ""), reverse=True)
    return scrub({"notices": notices[:LIMIT], "total": len(notices)})
