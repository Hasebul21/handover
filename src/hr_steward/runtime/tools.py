"""The tool registry. Each tool's effect class is declared here in code, never by the model."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class Effect(StrEnum):
    READ = "read"
    REVERSIBLE_WRITE = "reversible_write"
    IRREVERSIBLE = "irreversible"


WRITE_EFFECTS = frozenset({Effect.REVERSIBLE_WRITE, Effect.IRREVERSIBLE})


@dataclass(frozen=True)
class ToolResult:
    """`summary` is short, code-written text for the trace. `data` goes to the caller only."""

    summary: str
    data: Any = None


Adapter = Callable[[dict[str, Any]], Awaitable[ToolResult]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    effect: Effect
    adapter: Adapter


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, name: str, effect: Effect, adapter: Adapter) -> ToolSpec:
        if not isinstance(effect, Effect):
            raise TypeError(f"{name}: effect must be an Effect, got {effect!r}")
        if name in self._tools:
            raise ValueError(f"{name}: a tool with this name is already registered")
        spec = ToolSpec(name=name, effect=effect, adapter=adapter)
        self._tools[name] = spec
        return spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def __contains__(self, name: object) -> bool:
        return name in self._tools
