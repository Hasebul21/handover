"""The Safety page (decision 30), for HR users: the feature and tool switches in force
(STOP-02, STOP-03) and each run's summary: outcome, requests by outcome, denials by rule,
the most used rules and the cost."""

import json
from typing import Any

from handover.portal.requests import trace_files
from handover.portal.viewer import Viewer
from handover.portal.workspace import Workspace
from handover.runtime.switches import read_switches

SUMMARY_FIELDS = (
    "outcome",
    "duration_ms",
    "requests_by_outcome",
    "denials_by_rule",
    "top_rules",
    "model_calls",
    "injection_suspected",
    "cost_usd",
    "cost_per_request_usd",
)


def safety_page(ws: Workspace, viewer: Viewer) -> dict[str, Any]:
    viewer.require_hr()
    switches = read_switches(ws.traces)
    runs = []
    for path in trace_files(ws):
        data = path.read_bytes()
        last = None
        for raw in data[: data.rfind(b"\n") + 1].split(b"\n"):
            if b'"run_summary"' in raw:
                record = json.loads(raw)
                if record.get("control") == "run_summary":
                    last = record
        if last is not None:
            runs.append(
                {"run_id": path.stem, "ts": last.get("ts")}
                | {k: last.get(k) for k in SUMMARY_FIELDS}
            )
    runs.sort(key=lambda r: r["run_id"], reverse=True)
    denials: dict[str, int] = {}
    for run in runs:
        for rule, count in (run["denials_by_rule"] or {}).items():
            denials[rule] = denials.get(rule, 0) + count
    return {
        "switches": {
            "paused_features": sorted(switches.paused_features),
            "tools_off": sorted(switches.tools_off),
        },
        "runs": runs,
        "denials_by_rule": dict(sorted(denials.items())),
    }
