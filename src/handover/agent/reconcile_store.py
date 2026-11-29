"""What the nightly reconciliation (RECON-01) remembers between runs.

Two things live in the agent database, in `loop_marks`, and nothing else does:

- the last sandbox day the loop looked at, so it can tell when the day changes. The first
  look in a new workspace only records the day, so a fresh clone does not start with a check;
- for each record that has a case open, the case ID and the employee it is filed under, so a
  later day's finding about the same record goes to that case.

The check itself never writes here, to the ledger or to a balance. Only the loop and the
handler of the check write these marks, after the check has read and traced everything.
"""

import json
from typing import Any

from handover import clock
from handover.state import AgentState

# The channel of the request the loop makes for the check. The portal's request list and the
# status timeline leave it out: it is the loop's own work, not a request from a person.
CHANNEL = "schedule:reconcile"
SEEN = "reconcile:day_seen"
CASE = "reconcile:case:"


class ReconcileStore:
    def __init__(self, state: AgentState) -> None:
        self._state = state

    def _get(self, name: str) -> str | None:
        rows = self._state.query("SELECT value FROM loop_marks WHERE name = ?", name)
        return rows[0][0] if rows else None

    def _set(self, name: str, value: str) -> None:
        self._state.execute(
            "INSERT INTO loop_marks (name, value, ts) VALUES (?, ?, ?) "
            "ON CONFLICT (name) DO UPDATE SET value = excluded.value, ts = excluded.ts",
            name,
            value,
            clock.utc_now().isoformat(timespec="seconds"),
        )

    def day_seen(self) -> str | None:
        """The last sandbox day the loop looked at or checked, as YYYY-MM-DD."""
        return self._get(SEEN)

    def see_day(self, day: str) -> None:
        self._set(SEEN, day)

    def case_for(self, record_key: str) -> dict[str, Any] | None:
        """The case open for a record: `{"case_id": ..., "owner": ...}`, or None."""
        found = self._get(f"{CASE}{record_key}")
        return json.loads(found) if found else None

    def remember_case(self, record_key: str, case_id: str, owner: str) -> None:
        self._set(
            f"{CASE}{record_key}", json.dumps({"case_id": case_id, "owner": owner}, sort_keys=True)
        )
