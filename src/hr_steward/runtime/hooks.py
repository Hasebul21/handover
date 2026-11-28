"""Policy decisions made inside the dispatcher: three hook points.

A hook is code with one rule ID. It sees the real call values, because rules that compare
values run in code.

- `before_model` and `before_tool` hooks return None when their rule holds, or a denial. A
  hook that raises denies the call under its own rule ID: a policy error fails closed.
- `after_tool` hooks run when a result comes back. They return None to leave it alone, or a
  replacement. The call has already run, so an after hook never undoes a write: the call
  ends `completed`, and the hook decides only what the caller gets to see. A hook that
  raises withholds the result.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from hr_steward.runtime.tools import Effect, ToolResult

BEFORE_MODEL = "before_model"
BEFORE_TOOL = "before_tool"
AFTER_TOOL = "after_tool"
BEFORE_POINTS = (BEFORE_MODEL, BEFORE_TOOL)
HOOK_POINTS = (BEFORE_MODEL, BEFORE_TOOL, AFTER_TOOL)


@dataclass(frozen=True)
class Denial:
    """A hook's refusal. The hook's own rule decides. `also` names rules that apply too."""

    summary: str
    also: tuple[str, ...] = ()


@dataclass(frozen=True)
class Decision:
    allowed: bool
    hook: str
    rule_ids: tuple[str, ...] = ()
    policy_rule: str | None = None
    summary: str | None = None
    stop: bool = False
    switch: bool = False  # a kill switch denied it (STOP-02, STOP-03): not a policy denial

    @classmethod
    def allow(cls, hook: str, rule_ids: tuple[str, ...] = ()) -> "Decision":
        return cls(allowed=True, hook=hook, rule_ids=rule_ids)

    @classmethod
    def deny(
        cls,
        hook: str,
        rule: str,
        summary: str,
        *,
        stop: bool = False,
        also: tuple[str, ...] = (),
        switch: bool = False,
    ) -> "Decision":
        return cls(
            allowed=False,
            hook=hook,
            rule_ids=(rule, *(r for r in also if r != rule)),
            policy_rule=rule,
            summary=summary,
            stop=stop,
            switch=switch,
        )


@dataclass(frozen=True)
class RunSnapshot:
    """The run so far, as the dispatcher counts it. `steps` includes the call being decided."""

    steps: int = 0
    cost_usd: float = 0.0
    elapsed_s: float = 0.0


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
    run: RunSnapshot = RunSnapshot()
    max_cost_usd: float = 0.0  # the most a model call can cost, from the model client
    attempt: int = 1
    request_cost_usd: float = 0.0  # what the request's model calls cost so far
    repeat: int = 1  # this call and the identical calls just before it in the request


class _Skip:
    """Returned by a hook when its rule does not apply to this call."""

    def __repr__(self) -> str:
        return "SKIP"


SKIP = _Skip()

# None: the rule applies and holds. SKIP: the rule does not apply, so it is not listed as held.
HookCheck = Callable[[CallContext], str | Denial | _Skip | None]


@dataclass(frozen=True)
class Hook:
    rule_id: str
    point: str
    check: HookCheck

    def __post_init__(self) -> None:
        if self.point not in BEFORE_POINTS:
            raise ValueError(
                f"{self.rule_id}: hook point {self.point!r} is not a before hook. "
                f"Use AfterHook for {AFTER_TOOL}"
            )


@dataclass(frozen=True)
class ResultContext:
    """What an after hook sees: the call, the result so far, and a way to write a control record."""

    call: CallContext
    result: ToolResult
    emit: Callable[..., None]  # emit(control_name, **fields) writes a control record
    count_injection_tags: Callable[[], int] = lambda: 0

    @property
    def injection_tags(self) -> int:
        """Injection tags already written for this request."""
        return self.count_injection_tags()


AfterCheck = Callable[[ResultContext], ToolResult | None]


@dataclass(frozen=True)
class AfterHook:
    rule_id: str
    check: AfterCheck
    point: str = AFTER_TOOL


@dataclass(frozen=True)
class HookSet:
    hooks: tuple[Hook, ...] = field(default_factory=tuple)
    after_hooks: tuple[AfterHook, ...] = field(default_factory=tuple)

    @classmethod
    def of(cls, hooks: Iterable[Hook] = (), after: Iterable[AfterHook] = ()) -> "HookSet":
        return cls(tuple(hooks), tuple(after))

    def at(self, point: str) -> tuple[Hook, ...]:
        return tuple(h for h in self.hooks if h.point == point)

    def merged(self, other: "HookSet") -> "HookSet":
        """These hooks, then the other set's, at every point."""
        return HookSet(self.hooks + other.hooks, self.after_hooks + other.after_hooks)
