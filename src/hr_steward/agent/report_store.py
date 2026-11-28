"""The `reports` table (decision 31) and REPORT-06, one report per month.

A report run claims its month before it reads anything. The database allows one row per
month that is `running` or `ready`, so a second run for that month is refused, whichever
process asks. A run that was cut short by a crash keeps its row, and the same request
picks it up again when it resumes. A failed or cancelled run frees the month for a new one.

The scheduled run also keeps three marks in `loop_marks`:

- the cursor: the last month the scheduled run finished. The next scheduled report is the
  month after it, once that month has ended.
- the run record: the latest scheduled run, `running` while it works and `done` when it
  ends. A crash leaves `running`; the next run changes it to `maybe_done` and says so.
- the heartbeat: when the loop last checked for a scheduled report, and the last scheduled
  run that finished with a ready report.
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
CURSOR_MARK = "report_cursor"
RUN_MARK = "report_run"
HEARTBEAT_MARK = "report_heartbeat"
RUN_STATES = ("running", "done", "maybe_done")


@dataclass(frozen=True)
class Claim:
    ok: bool
    holder: dict[str, Any] | None = None  # the row that holds the month, when refused
    # The request's own ready row, when a crash came after the report was saved: the
    # request only has to make sure the notice went out.
    ready: dict[str, Any] | None = None


def _now() -> str:
    return clock.utc_now().isoformat(timespec="seconds")


class ReportStore:
    def __init__(self, state: AgentState) -> None:
        self._state = state

    def claim(
        self, month: str, *, run_id: str, request_id: str, trigger: str, requested_by: str | None
    ) -> Claim:
        self._note_request(month, run_id, request_id)
        held = self.active(month)
        if held is not None:
            if held["request_id"] == request_id and held["status"] == "running":
                # The same request, resumed after a crash: it carries on in this run.
                self._state.execute(
                    "UPDATE reports SET run_id = ? WHERE report_id = ?", run_id, held["report_id"]
                )
                return Claim(True)
            if held["request_id"] == request_id and held["status"] == "ready":
                # The same request, resumed after a crash that came after the save.
                return Claim(True, ready=held)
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

    # --- the scheduled run: cursor, run record, heartbeat ---

    def _mark(self, name: str) -> Any:
        rows = self._state.query("SELECT value FROM loop_marks WHERE name = ?", name)
        return json.loads(rows[0][0]) if rows else None

    def _set_mark(self, name: str, value: Any) -> None:
        self._state.execute(
            "INSERT INTO loop_marks (name, value, ts) VALUES (?, ?, ?) "
            "ON CONFLICT (name) DO UPDATE SET value = excluded.value, ts = excluded.ts",
            name,
            json.dumps(value, sort_keys=True),
            _now(),
        )

    def cursor(self) -> str | None:
        """The last month the scheduled run finished."""
        value = self._mark(CURSOR_MARK)
        return None if value is None else str(value)

    def set_cursor(self, month: str) -> None:
        self._set_mark(CURSOR_MARK, month)

    def run_record(self) -> dict[str, Any] | None:
        return self._mark(RUN_MARK)

    def start_run(
        self, month: str, run_id: str, key: str, resumed: dict[str, Any] | None = None
    ) -> None:
        record = {
            "month": month,
            "run_id": run_id,
            "key": key,
            "request_id": resumed.get("request_id") if resumed else None,
            "state": "running",
            "outcome": None,
            "started_at": _now(),
            "finished_at": None,
        }
        if resumed is not None:
            record["resumed_from"] = {"run_id": resumed["run_id"], "state": resumed["state"]}
        self._set_mark(RUN_MARK, record)

    def mark_maybe_done(self) -> dict[str, Any] | None:
        """A record a crash left `running`: nobody knows how far it got."""
        record = self.run_record()
        if record is None or record["state"] != "running":
            return None
        record["state"] = "maybe_done"
        self._set_mark(RUN_MARK, record)
        return record

    def finish_run(self, outcome: str) -> dict[str, Any] | None:
        record = self.run_record()
        if record is None or record["state"] != "running":
            return None
        record.update(state="done", outcome=outcome, finished_at=_now())
        self._set_mark(RUN_MARK, record)
        return record

    def _note_request(self, month: str, run_id: str, request_id: str) -> None:
        record = self.run_record()
        if (
            record is not None
            and record["state"] == "running"
            and (record["month"], record["run_id"]) == (month, run_id)
            and record["request_id"] != request_id
        ):
            record["request_id"] = request_id
            self._set_mark(RUN_MARK, record)

    def heartbeat(self) -> dict[str, Any]:
        return self._mark(HEARTBEAT_MARK) or {}

    def beat(self) -> None:
        """The loop checked for a scheduled report just now."""
        self._set_mark(HEARTBEAT_MARK, {**self.heartbeat(), "last_check_at": _now()})

    def succeeded(self, record: dict[str, Any]) -> None:
        self._set_mark(
            HEARTBEAT_MARK,
            {
                **self.heartbeat(),
                "last_success_at": record["finished_at"],
                "last_success_run_id": record["run_id"],
                "last_success_month": record["month"],
            },
        )
