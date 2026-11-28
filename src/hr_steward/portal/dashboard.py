"""The Dashboard (decision 30): request counts by status and by route, open cases, and the
latest requests, for what the viewer may see."""

from collections import Counter
from typing import Any

from hr_steward.portal.cases import cases_page
from hr_steward.portal.requests import all_visible, by_status
from hr_steward.portal.viewer import Viewer
from hr_steward.portal.workspace import Workspace


def dashboard_page(ws: Workspace, viewer: Viewer) -> dict[str, Any]:
    pairs = all_visible(ws, viewer)
    cases = cases_page(ws, viewer)["cases"]
    return {
        "total": len(pairs),
        "by_status": by_status(pairs),
        "by_route": dict(sorted(Counter(row["route"] or "unrouted" for _, row in pairs).items())),
        "open_cases": sum(1 for c in cases if c["status"] == "open"),
        "latest": [row for _, row in pairs[:5]],
    }
