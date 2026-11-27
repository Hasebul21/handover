"""Policy decisions made inside the dispatcher."""

from dataclasses import dataclass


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
