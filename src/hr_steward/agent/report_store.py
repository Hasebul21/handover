"""The `reports` table (decision 31) and REPORT-06, one report per month.

A report run claims its month before it reads anything. The database allows one row per
month that is `running` or `ready`, so a second run for that month is refused, whichever
process asks. A run that was cut short by a crash keeps its row, and the same request
picks it up again when it resumes. A failed or cancelled run frees the month for a new one.
"""

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from hr_steward import clock
from hr_steward.state import AgentState

ACTIVE = ("running", "ready")
COLUMNS = (
    "report_id",
    "month",
    "run_id",
    "request_id",
    "status",
    "trigger",
    "requested_by",
    "md_path",
    "csv_path",
    "totals",
    "flags",
    "summary",
    "partial",
    "started_at",
    "finished_at",
)
JSON_COLUMNS = ("totals", "flags", "summary")
MONTH_MARK = "sandbox_month"


@dataclass(frozen=True)
class Claim:
    ok: bool
    holder: dict[str, Any] | None = None  # the row that holds the month, when refused


def _now() -> str:
    return clock.utc_now().isoformat(timespec="seconds")


class ReportStore:
    def __init__(self, state: AgentState) -> None:
        self._state = state

    def claim(
        self, month: str, *, run_id: str, request_id: str, trigger: str, requested_by: str | None
    ) -> Claim:
        held = self.active(month)
        if held is not None:
            if held["request_id"] == request_id and held["status"] == "running":
                # The same request, resumed after a crash: it carries on in this run.
                self._state.execute(
                    "UPDATE reports SET run_id = ? WHERE report_id = ?", run_id, held["report_id"]
                )
                return Claim(True)
            return Claim(False, held)
        try:
            self._state.execute(
                "INSERT INTO reports (month, run_id, request_id, status, trigger, requested_by, "
                "started_at) VALUES (?, ?, ?, 'running', ?, ?, ?)",
                month,
                run_id,
                request_id,
                trigger,
                requested_by,
                _now(),
            )
        except sqlite3.IntegrityError:
            return Claim(False, self.active(month))
        return Claim(True)

    def finish(self, request_id: str, month: str, status: str, **fields: Any) -> None:
        """Close the request's running row for the month with its final status."""
        values = {
            k: json.dumps(v, sort_keys=True) if k in JSON_COLUMNS else v for k, v in fields.items()
        }
        sets = "".join(f", {k} = ?" for k in values)
        self._state.execute(
            f"UPDATE reports SET status = ?, finished_at = ?{sets} "
            "WHERE request_id = ? AND month = ? AND status = 'running'",
            status,
            _now(),
            *values.values(),
            request_id,
            month,
        )

    def active(self, month: str) -> dict[str, Any] | None:
        rows = self.rows(month=month, statuses=ACTIVE)
        return rows[0] if rows else None

    def rows(
        self, *, month: str | None = None, statuses: tuple[str, ...] | None = None
    ) -> list[dict[str, Any]]:
        sql = f"SELECT {', '.join(COLUMNS)} FROM reports WHERE 1 = 1"
        args: list[Any] = []
        if month is not None:
            sql += " AND month = ?"
            args.append(month)
        if statuses is not None:
            sql += f" AND status IN ({', '.join('?' for _ in statuses)})"
            args.extend(statuses)
        out = []
        for row in self._state.query(sql + " ORDER BY report_id", *args):
            item = dict(zip(COLUMNS, row, strict=True))
            for key in JSON_COLUMNS:
                if item[key] is not None:
                    item[key] = json.loads(item[key])
            out.append(item)
        return out

    # --- the month the loop last saw ---

    def month_seen(self) -> str | None:
        rows = self._state.query("SELECT value FROM loop_marks WHERE name = ?", MONTH_MARK)
        return str(rows[0][0]) if rows else None

    def see_month(self, month: str) -> None:
        self._state.execute(
            "INSERT INTO loop_marks (name, value, ts) VALUES (?, ?, ?) "
            "ON CONFLICT (name) DO UPDATE SET value = excluded.value, ts = excluded.ts",
            MONTH_MARK,
            month,
            _now(),
        )
