"""Message claims: each message is processed exactly once, keyed by its ID and its content.

A message is claimed before its request starts. The claim stores a fingerprint of the
payload, so the same message ID with changed content is a conflict, not a duplicate
(FUND-04). A claim that a crash left `in_progress` is resumed with the same request ID, so
its effects, which are keyed by message ID or request ID, are never made twice.
"""

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from typing import Any, Literal

from handover import clock
from handover.state import AgentState

ClaimKind = Literal["new", "resume", "duplicate", "conflict", "already_done"]


def fingerprint(payload: dict[str, Any]) -> str:
    """sha256 of the payload as canonical JSON: sorted keys, no spaces, UTF-8."""
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Claim:
    kind: ClaimKind
    request_id: str
    first_request_id: str | None = None  # the request that holds the message ID
    prior_outcome: str | None = None
    prior_status: str | None = None  # `decided` when a crash came after the outcome was known


def _now() -> str:
    return clock.utc_now().isoformat(timespec="seconds")


class Claims:
    def __init__(self, state: AgentState) -> None:
        self._state = state

    @property
    def state(self) -> AgentState:
        """The agent database these claims live in."""
        return self._state

    def next_id(self, prefix: str, day: str) -> str:
        """The next `PREFIX-YYYYMMDD-NNNN` for the day. Never reused."""
        key = f"{prefix}-{day}"
        self._state.execute(
            "INSERT INTO id_counters (key, value) VALUES (?, 1) "
            "ON CONFLICT (key) DO UPDATE SET value = value + 1",
            key,
        )
        value = self._state.query("SELECT value FROM id_counters WHERE key = ?", key)[0][0]
        return f"{key}-{value:04d}"

    def case_id_for(self, request_id: str, purpose: str, day: str) -> str:
        """The case ID a request uses for a purpose. A resumed request gets the same one."""
        found = self._state.query(
            "SELECT case_id FROM request_cases WHERE request_id = ? AND purpose = ?",
            request_id,
            purpose,
        )
        if found:
            return found[0][0]
        case_id = self.next_id("CASE", day)
        self._state.execute(
            "INSERT INTO request_cases (request_id, purpose, case_id) VALUES (?, ?, ?)",
            request_id,
            purpose,
            case_id,
        )
        return case_id

    def claim(
        self,
        message_id: str,
        fingerprint_hex: str,
        *,
        file_name: str,
        run_id: str,
        new_request_id: str,
    ) -> Claim:
        """Claim a message, or say why it is not new.

        - `new`: first sight. The claim holds `new_request_id`.
        - `resume`: a crash left this message's claim open. Same content, same file.
        - `already_done`: this same file finished before; only its mark was lost.
        - `duplicate`: the ID finished before with the same content (another copy).
        - `conflict`: the ID was seen before with different content.
        """
        try:
            self._state.execute(
                "INSERT INTO message_claims (message_id, fingerprint, file_name, request_id, "
                "run_id, status, claimed_at) VALUES (?, ?, ?, ?, ?, 'in_progress', ?)",
                message_id,
                fingerprint_hex,
                file_name,
                new_request_id,
                run_id,
                _now(),
            )
            return Claim("new", new_request_id)
        except sqlite3.IntegrityError:
            pass
        row = self._state.query(
            "SELECT fingerprint, file_name, request_id, status, outcome FROM message_claims "
            "WHERE message_id = ?",
            message_id,
        )[0]
        fp, first_file, first_request, status, outcome = row
        if fp != fingerprint_hex:
            return Claim("conflict", new_request_id, first_request, outcome)
        if first_file == file_name:
            if status == "in_progress":
                return Claim("resume", first_request, first_request)
            return Claim("already_done", first_request, first_request, outcome, status)
        if status == "in_progress":
            # Another copy of a message whose first copy a crash left open. It waits: the
            # first copy is resumed by its own file, and this copy is a duplicate after.
            return Claim("duplicate", new_request_id, first_request, None)
        return Claim("duplicate", new_request_id, first_request, outcome)

    def decide(self, message_id: str, request_id: str, outcome: str) -> None:
        """Record the outcome before the request's `request_end` is written. A crash after
        this point leaves a claim that is closed, never run again."""
        self._state.execute(
            "UPDATE message_claims SET status = 'decided', outcome = ? "
            "WHERE message_id = ? AND request_id = ? AND status = 'in_progress'",
            outcome,
            message_id,
            request_id,
        )

    def finish(self, message_id: str, request_id: str, outcome: str) -> None:
        """Close the claim that holds this request. A duplicate's request holds no claim."""
        self._state.execute(
            "UPDATE message_claims SET status = 'done', outcome = ?, finished_at = ? "
            "WHERE message_id = ? AND request_id = ?",
            outcome,
            _now(),
            message_id,
            request_id,
        )

    def status(self, message_id: str) -> tuple[str, str | None] | None:
        rows = self._state.query(
            "SELECT status, outcome FROM message_claims WHERE message_id = ?", message_id
        )
        return (rows[0][0], rows[0][1]) if rows else None
