"""Policy decisions made inside the dispatcher.

A hook is code with one rule ID. It sees the real call values, because rules that compare
values run in code. It returns None when its rule holds, or a short denial summary. A hook
that raises denies the call under its own rule ID: a policy error fails closed.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from hr_steward.runtime.tools import Effect

BEFORE_MODEL = "before_model"
BEFORE_TOOL = "before_tool"
HOOK_POINTS = (BEFORE_MODEL, BEFORE_TOOL)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    hook: str
    rule_ids: tuple[str, ...] = ()
    policy_rule: str | None = None
    summary: str | None = None
    stop: bool = False

    @classmethod
    def allow(cls, hook: str, rule_ids: tuple[str, ...] = ()) -> "Decision":
        return cls(allowed=True, hook=hook, rule_ids=rule_ids)

    @classmethod
    def deny(cls, hook: str, rule: str, summary: str, *, stop: bool = False) -> "Decision":
        return cls(
            allowed=False,
            hook=hook,
            rule_ids=(rule,),
            policy_rule=rule,
            summary=summary,
            stop=stop,
        )


@dataclass(frozen=True)
class CallContext:
    """What a hook sees: the call as code built it, with real argument values."""

    kind: str
    name: str
    args: dict[str, Any]
    effect: Effect | None
    request_id: str
    feature: str
    route: str | None
    step: int


HookCheck = Callable[[CallContext], str | None]


@dataclass(frozen=True)
class Hook:
    rule_id: str
    point: str
    check: HookCheck

    def __post_init__(self) -> None:
        if self.point not in HOOK_POINTS:
            raise ValueError(f"{self.rule_id}: hook point {self.point!r} is not available")


@dataclass(frozen=True)
class HookSet:
    hooks: tuple[Hook, ...] = field(default_factory=tuple)

    @classmethod
    def of(cls, hooks: Iterable[Hook]) -> "HookSet":
        return cls(tuple(hooks))

    def at(self, point: str) -> tuple[Hook, ...]:
        return tuple(h for h in self.hooks if h.point == point)
