"""Where the portal reads from: the two databases, the traces, the cases and the reports.

Both databases are opened with the URI `mode=ro`, so a portal read can never write, and a
missing file is read as empty instead of being created.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from handover import clock
from handover.policy.rules import Rules, load_rules, read_clock, run_clock_path


@dataclass(frozen=True)
class Workspace:
    root: Path
    rules_path: Path
    sandbox_db: Path
    state_db: Path
    traces: Path
    outputs: Path
    mailbox: Path
    scenarios: Path
    _rules: list[Rules] = field(default_factory=list, compare=False, repr=False)

    @classmethod
    def at(
        cls,
        root: Path | str,
        *,
        rules_path: Path | str | None = None,
        sandbox_db: Path | str | None = None,
        state_db: Path | str | None = None,
    ) -> "Workspace":
        root = Path(root)

        def under(value: Path | str | None, default: Path) -> Path:
            path = Path(value) if value is not None else default
            return path if path.is_absolute() else root / path

        return cls(
            root=root,
            rules_path=under(rules_path, Path("rules") / "rules.yaml"),
            sandbox_db=under(sandbox_db, Path("data") / "hr_sandbox.db"),
            state_db=under(state_db, Path("data") / "agent_state.db"),
            traces=root / "traces",
            outputs=root / "outputs",
            mailbox=root / "mailbox",
            scenarios=root / "tests" / "fixtures" / "scenarios",
        )

    def rules(self) -> Rules:
        if not self._rules:
            self._rules.append(load_rules(self.rules_path))
        return self._rules[0]

    def today(self) -> date:
        # The sandbox date is read from the file each time: it can move while the portal runs.
        return clock.today(
            read_clock(
                self.rules_path, self.rules().data.clock, run_clock=run_clock_path(self.root)
            )
        )

    @contextmanager
    def hr(self) -> Iterator[sqlite3.Connection]:
        """The sandbox HR database, read-only."""
        with _read_only(self.sandbox_db) as conn:
            yield conn

    @contextmanager
    def state(self) -> Iterator[sqlite3.Connection | None]:
        """The agent database, read-only, or None before the agent has made it."""
        if not self.state_db.is_file():
            yield None
            return
        with _read_only(self.state_db) as conn:
            yield conn


@contextmanager
def _read_only(path: Path) -> Iterator[sqlite3.Connection]:
    uri = f"{path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def rows(conn: sqlite3.Connection | None, sql: str, *args: Any) -> list[dict[str, Any]]:
    if conn is None:
        return []
    return [dict(row) for row in conn.execute(sql, args)]


def has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(row[1] == column for row in conn.execute(f"PRAGMA table_info({table})"))
