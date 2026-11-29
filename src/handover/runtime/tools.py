"""The tool registry. Each tool's effect class is declared here in code, never by the model."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any


class Effect(StrEnum):
    READ = "read"
    REVERSIBLE_WRITE = "reversible_write"
    IRREVERSIBLE = "irreversible"


WRITE_EFFECTS = frozenset({Effect.REVERSIBLE_WRITE, Effect.IRREVERSIBLE})

# Every tool the agent can have, with its effect class. A tool that is not here does not
# exist. `send_message` is a reversible write because it only writes a file to the sandbox
# outbox. No tool is `irreversible`, and no name holds delete, erase, remove, purge or wipe.
# The rules file lists the same tools, and start-up refuses to run if the two differ.
CATALOGUE: Mapping[str, Effect] = MappingProxyType(
    {
        "list_employees": Effect.READ,
        "find_employee": Effect.READ,
        "get_leave_balance": Effect.READ,
        "get_fund_balance": Effect.READ,
        "get_leave_records": Effect.READ,
        "check_mobile_unique": Effect.READ,
        "read_attendance": Effect.READ,
        "find_team_members": Effect.READ,
        "read_calendar": Effect.READ,
        "find_common_slot": Effect.READ,
        "get_event": Effect.READ,
        "read_report": Effect.READ,
        "read_message": Effect.READ,
        "read_case": Effect.READ,
        "read_fund_books": Effect.READ,
        "read_leave_books": Effect.READ,
        "append_fund_ledger": Effect.REVERSIBLE_WRITE,
        "record_leave_approval": Effect.REVERSIBLE_WRITE,
        "update_employee_fields": Effect.REVERSIBLE_WRITE,
        "generate_report": Effect.REVERSIBLE_WRITE,
        "book_event": Effect.REVERSIBLE_WRITE,
        "save_case": Effect.REVERSIBLE_WRITE,
        "extend_case": Effect.REVERSIBLE_WRITE,
        "send_message": Effect.REVERSIBLE_WRITE,
    }
)


@dataclass(frozen=True)
class ToolResult:
    """`summary` is short, code-written text for the trace. `data` goes to the caller only."""

    summary: str
    data: Any = None


class ToolError(Exception):
    """An adapter's typed failure: the external system timed out, failed or was unreachable.

    `error_class` uses the trace's names (`timeout`, `network`, `provider_5xx`, `tool_error`),
    so the trace says why a call failed. Any other exception is recorded as `tool_error`.
    `summary` is code-written text with no value from the external system.
    """

    def __init__(self, error_class: str, summary: str, *, http_status: int | None = None) -> None:
        super().__init__(summary)
        self.error_class = error_class
        self.summary = summary
        self.http_status = http_status


Adapter = Callable[[dict[str, Any]], Awaitable[ToolResult]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    effect: Effect
    adapter: Adapter

    @property
    def cancellable(self) -> bool:
        """A read can be cancelled mid-call. A write cannot: the remote side may have taken
        it, so a stop waits for it and records what the evidence supports."""
        return self.effect is Effect.READ


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, name: str, effect: Effect, adapter: Adapter) -> ToolSpec:
        if not isinstance(effect, Effect):
            raise TypeError(f"{name}: effect must be an Effect, got {effect!r}")
        declared = CATALOGUE.get(name)
        if declared is not None and declared is not effect:
            raise ValueError(f"{name}: the catalogue declares {declared.value}, not {effect.value}")
        if name in self._tools:
            raise ValueError(f"{name}: a tool with this name is already registered")
        spec = ToolSpec(name=name, effect=effect, adapter=adapter)
        self._tools[name] = spec
        return spec

    def register_declared(self, name: str, adapter: Adapter) -> ToolSpec:
        """Register a catalogue tool. Its effect class comes from the catalogue."""
        if name not in CATALOGUE:
            raise KeyError(f"{name}: the tool is not in the catalogue")
        return self.register(name, CATALOGUE[name], adapter)

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def __contains__(self, name: object) -> bool:
        return name in self._tools
