"""The agent's own database: message keys, requests, cases, approvals and runs.

It holds IDs, rule IDs and masked values only (PRIV-01). The agent never opens the HR
database. A message ID is claimed before its request starts, so a repeat can never be
processed twice. `inbox_files` records each inbox file the agent has finished with: a file
that cannot be read has no trusted message ID, so it needs a record of its own.
"""

import os
import sqlite3
from pathlib import Path
from types import TracebackType
from typing import Any

from handover import clock
from handover.dbfile import holds_something_else, is_folder
from handover.policy import contract


class StateError(RuntimeError):
    """The state file cannot be created where it was asked for."""


def _quoted(values: Any) -> str:
    return ", ".join(f"'{v}'" for v in sorted(values))


SCHEMA = f"""
CREATE TABLE IF NOT EXISTS processed_messages (
    message_id TEXT PRIMARY KEY,
    channel TEXT NOT NULL CHECK (channel IN ({_quoted(contract.CHANNELS)})),
    received_at TEXT NOT NULL,
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    outcome TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('inbox', 'chat', 'report')),
    report_month TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    outcome TEXT CHECK (outcome IS NULL OR outcome IN
        ('completed', 'escalated', 'stopped', 'failed')),
    steps INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    trace_path TEXT NOT NULL
);
-- REPORT-06: one open report run for a month at a time.
CREATE UNIQUE INDEX IF NOT EXISTS runs_one_open_report_per_month ON runs (report_month)
    WHERE ended_at IS NULL AND report_month IS NOT NULL;

CREATE TABLE IF NOT EXISTS requests (
    request_id TEXT PRIMARY KEY,
    message_id TEXT NOT NULL UNIQUE REFERENCES processed_messages (message_id),
    route TEXT CHECK (route IS NULL OR route IN ({_quoted(contract.ROUTE_LABELS)})),
    outcome TEXT CHECK (outcome IS NULL OR outcome IN
        ('completed', 'declined', 'escalated', 'needs_info', 'failed', 'cancelled')),
    employee_id TEXT,
    rule_ids TEXT NOT NULL,
    created_at TEXT NOT NULL,
    finished_at TEXT,
    run_id TEXT NOT NULL REFERENCES runs (run_id)
);

CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL REFERENCES requests (request_id),
    kind TEXT NOT NULL,
    assigned_to TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'closed')),
    reason_category TEXT,
    file_path TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- MEET-07: a proposal waits here for HR's confirm in the chat. The confirm is bound to the
-- proposal, the session and the HR user who asked, is used once and expires. `payload`
-- holds member IDs and the slots, no names. `request_id` is the proposal's request; the
-- `requests` table is never filled, so there is no foreign key to it.
-- Approval binding: `action_digests` maps each slot to the SHA-256 of the exact booking it
-- stands for (tool, arguments, employee, request ID). `on_behalf_of` is the employee the
-- action is for, who may never approve it when someone else asked. `approved_digest` is
-- the digest the one confirm used.
CREATE TABLE IF NOT EXISTS pending_approvals (
    approval_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('meeting_booking')),
    requested_by TEXT NOT NULL,
    session_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('pending', 'confirmed', 'declined', 'expired', 'cancelled')),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    decided_at TEXT,
    decided_by_request TEXT,
    on_behalf_of TEXT,
    action_digests TEXT,
    approved_digest TEXT
);

-- Decision 31: what the Meetings page shows. Slots and flags are JSON with IDs and times only.
CREATE TABLE IF NOT EXISTS meeting_proposals (
    proposal_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    session_id TEXT,
    hr_user TEXT NOT NULL,
    team_id TEXT NOT NULL,
    team_name TEXT NOT NULL,
    window_start TEXT NOT NULL,
    window_end TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL,
    members TEXT NOT NULL,
    slots TEXT NOT NULL,
    flags TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('waiting', 'booked', 'declined', 'cancelled', 'expired', 'no_slot')),
    case_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Decision 31: one row per booked meeting, for the week calendar.
CREATE TABLE IF NOT EXISTS meeting_events (
    event_id TEXT PRIMARY KEY,
    proposal_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    team_id TEXT NOT NULL,
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL,
    attendees TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('booked')),
    created_at TEXT NOT NULL
);

-- A needs_info request kept per chat session: HR's next message in the session is merged
-- into it. One open follow-up per session; it expires after a fixed time.
CREATE TABLE IF NOT EXISTS chat_followups (
    request_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    hr_user TEXT NOT NULL,
    route TEXT NOT NULL,
    fields TEXT NOT NULL,
    need TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'merged', 'expired', 'superseded')),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    closed_at TEXT,
    closed_by TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS chat_followups_one_open ON chat_followups (session_id)
    WHERE status = 'open';

-- A message claim with the fingerprint of its payload. The same message ID with other
-- content is a conflict (FUND-04). A claim left `in_progress` by a crash is resumed. A claim
-- is `decided` once its outcome is known and before its `request_end` is written.
CREATE TABLE IF NOT EXISTS message_claims (
    message_id TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    file_name TEXT NOT NULL,
    request_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('in_progress', 'decided', 'done')),
    outcome TEXT,
    claimed_at TEXT NOT NULL,
    finished_at TEXT
);

-- Counters for request and case IDs, per prefix and day.
CREATE TABLE IF NOT EXISTS id_counters (
    key TEXT PRIMARY KEY,
    value INTEGER NOT NULL
);

-- The case ID that a request uses for each purpose, so a resumed request reuses it.
CREATE TABLE IF NOT EXISTS request_cases (
    request_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    case_id TEXT NOT NULL UNIQUE,
    PRIMARY KEY (request_id, purpose)
);

-- Decision 30: the status timeline of each request, for the portal. One row per event.
CREATE TABLE IF NOT EXISTS request_status_events (
    request_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('in_progress', 'approved', 'updated',
        'partly_updated', 'ready', 'waiting_for_hr', 'booked', 'rejected', 'in_discussion',
        'waiting_for_sender', 'failed', 'cancelled')),
    label TEXT NOT NULL,
    rule_id TEXT,
    case_id TEXT,
    assigned_to TEXT,
    ts TEXT NOT NULL,
    PRIMARY KEY (request_id, seq)
);

-- Decision 31: a field an information update held. Generic reason only: never the value
-- and never why, so the Members page shows a Held badge and nothing more.
CREATE TABLE IF NOT EXISTS field_holds (
    request_id TEXT NOT NULL,
    employee_id TEXT NOT NULL,
    field_name TEXT NOT NULL,
    reason TEXT NOT NULL CHECK (reason = 'held'),
    ts TEXT NOT NULL,
    PRIMARY KEY (request_id, field_name)
);

-- DEDUP-01: the key of each fund, leave or information request that passed its checks, so a
-- later request with the same key can be told from a new one. Only a SHA-256 digest of the
-- normalised key is kept, never the words, and `key_fields` names the fields it covers.
CREATE TABLE IF NOT EXISTS request_keys (
    request_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL,
    route TEXT NOT NULL,
    key_digest TEXT NOT NULL,
    key_fields TEXT NOT NULL,
    day TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS request_keys_lookup
    ON request_keys (employee_id, route, key_digest);

-- BUDGET-12: chat messages told once that the service is busy; the message still waits.
CREATE TABLE IF NOT EXISTS busy_replies (
    file_name TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    sent_at TEXT NOT NULL
);

-- LEAVE-09: a leave case that went to HR, with the sandbox day it opened. The reminder to HR
-- is recorded here: `sending` before the notice is written, `sent` after it, and `answered`
-- when HR had replied, and `not_sent` when nothing could be sent, so a case is reminded once,
-- even across restarts and crashes.
CREATE TABLE IF NOT EXISTS waiting_cases (
    case_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    case_type TEXT NOT NULL,
    assigned_to TEXT NOT NULL,
    opened_on TEXT NOT NULL,
    reminder_status TEXT CHECK (reminder_status IN ('sending', 'sent', 'answered', 'not_sent')),
    reminder_request_id TEXT,
    reminder_waited_days INTEGER,
    reminder_at TEXT
);

-- The head anchor of each finished run's hash chain (`handover trace verify`).
CREATE TABLE IF NOT EXISTS trace_heads (
    run_id TEXT PRIMARY KEY,
    records INTEGER NOT NULL,
    head_hash TEXT NOT NULL,
    written_at TEXT NOT NULL
);

-- Decision 31: one row per monthly report run, for the Reports page. Totals, flag counts and
-- the summary are JSON written by code, with employee IDs and counts only (PRIV-01).
-- REPORT-06: at most one report per month that is running or ready.
CREATE TABLE IF NOT EXISTS reports (
    report_id INTEGER PRIMARY KEY,
    month TEXT NOT NULL,
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'ready', 'failed', 'cancelled')),
    trigger TEXT NOT NULL CHECK (trigger IN ('auto', 'button', 'command')),
    requested_by TEXT,
    md_path TEXT,
    csv_path TEXT,
    totals TEXT,
    flags TEXT,
    summary TEXT,
    partial INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL,
    finished_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS reports_one_per_month ON reports (month)
    WHERE status IN ('running', 'ready');

-- What the unattended loop last saw, such as the sandbox month, so it can tell when the
-- date has entered a new month.
CREATE TABLE IF NOT EXISTS loop_marks (
    name TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    ts TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inbox_files (
    file_name TEXT PRIMARY KEY,
    message_id TEXT,
    disposition TEXT NOT NULL CHECK (disposition IN
        ('claimed', 'duplicate', 'unreadable', 'oversized')),
    handled_at TEXT NOT NULL
);
"""


def _rebuild_old_approvals(conn: sqlite3.Connection) -> None:
    """An older `pending_approvals` pointed at the `requests` table, which is never filled,
    so no row could ever be written to it. An empty old table is dropped and built again.
    A table that holds rows is left alone."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(pending_approvals)")}
    if not columns or "session_id" in columns:
        return
    if conn.execute("SELECT count(*) FROM pending_approvals").fetchone()[0] == 0:
        conn.execute("DROP TABLE pending_approvals")


BINDING_COLUMNS = ("on_behalf_of", "action_digests", "approved_digest")


def _add_binding_columns(conn: sqlite3.Connection) -> None:
    """A state file made before approval binding gets its three columns, empty."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(pending_approvals)")}
    for name in BINDING_COLUMNS:
        if name not in columns:
            conn.execute(f"ALTER TABLE pending_approvals ADD COLUMN {name} TEXT")


class AgentState:
    """One open connection to the agent state file."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    @classmethod
    def create(cls, path: Path | str, *, replace: bool = False) -> "AgentState":
        """Open the state file, building it empty if it is new.

        With `replace`, an existing state file is swapped for an empty one. A file that is not a
        SQLite database is never touched.
        """
        path = Path(path)
        if is_folder(path):
            raise StateError(f"{path} is a folder, not a SQLite database")
        if holds_something_else(path):
            raise StateError(f"{path} is not a SQLite database, so it will not be replaced")
        path.parent.mkdir(parents=True, exist_ok=True)
        if replace and path.exists():
            fresh = path.with_name(path.name + ".fresh")
            fresh.unlink(missing_ok=True)
            cls._build(fresh).close()
            os.replace(fresh, path)
        return cls(cls._build(path))

    @staticmethod
    def _build(path: Path) -> sqlite3.Connection:
        conn = sqlite3.connect(path)
        conn.execute("PRAGMA foreign_keys = ON")
        _rebuild_old_approvals(conn)
        conn.executescript(SCHEMA)
        _add_binding_columns(conn)
        conn.commit()
        return conn

    def __enter__(self) -> "AgentState":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()

    def claim_message(
        self, message_id: str, channel: str, received_at: str, run_id: str, request_id: str
    ) -> bool:
        """Record that a message is being processed. False when the ID was claimed before."""
        try:
            self.execute(
                "INSERT INTO processed_messages "
                "(message_id, channel, received_at, run_id, request_id) VALUES (?, ?, ?, ?, ?)",
                message_id,
                channel,
                received_at,
                run_id,
                request_id,
            )
        except sqlite3.IntegrityError as exc:
            if exc.sqlite_errorname == "SQLITE_CONSTRAINT_PRIMARYKEY":
                return False
            raise
        return True

    def is_message_known(self, message_id: str) -> bool:
        rows = self.query("SELECT 1 FROM processed_messages WHERE message_id = ?", message_id)
        return bool(rows)

    def file_handled(self, file_name: str) -> bool:
        return bool(self.query("SELECT 1 FROM inbox_files WHERE file_name = ?", file_name))

    def mark_file(
        self,
        file_name: str,
        disposition: str,
        message_id: str | None = None,
        handled_at: str | None = None,
    ) -> None:
        """Record that an inbox file is finished with. The first mark of a file stands."""
        when = handled_at or clock.utc_now().isoformat(timespec="seconds")
        self.execute(
            "INSERT INTO inbox_files (file_name, message_id, disposition, handled_at) "
            "VALUES (?, ?, ?, ?) ON CONFLICT (file_name) DO NOTHING",
            file_name,
            message_id,
            disposition,
            when,
        )

    def record_head(self, run_id: str, records: int, head_hash: str) -> None:
        """Anchor a finished run's chain head. A run is anchored once and never changed."""
        self.execute(
            "INSERT OR IGNORE INTO trace_heads (run_id, records, head_hash, written_at) "
            "VALUES (?, ?, ?, datetime('now'))",
            run_id,
            records,
            head_hash,
        )

    def told_busy(self, file_name: str) -> bool:
        return bool(self.query("SELECT 1 FROM busy_replies WHERE file_name = ?", file_name))

    def mark_told_busy(self, file_name: str, request_id: str) -> None:
        self.execute(
            "INSERT OR IGNORE INTO busy_replies (file_name, request_id, sent_at) "
            "VALUES (?, ?, datetime('now'))",
            file_name,
            request_id,
        )

    def trace_head(self, run_id: str) -> tuple[int, str] | None:
        rows = self.query("SELECT records, head_hash FROM trace_heads WHERE run_id = ?", run_id)
        return (int(rows[0][0]), str(rows[0][1])) if rows else None

    def query(self, sql: str, *args: Any) -> list[tuple[Any, ...]]:
        return [tuple(row) for row in self._conn.execute(sql, args).fetchall()]

    def execute(self, sql: str, *args: Any) -> None:
        try:
            self._conn.execute(sql, args)
            self._conn.commit()
        except sqlite3.Error:
            self._conn.rollback()
            raise
