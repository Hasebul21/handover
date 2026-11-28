"""A scripted model: it plays back fixed replies and failures in order.

It makes policy tests deterministic and lets a run work with no key. Its decisions are
scripted, not live, and every caller must say so.
"""

from dataclasses import dataclass
from typing import Any

from handover.runtime.model import ERROR_CLASSES, ModelError, ModelReply, ModelRequest


@dataclass(frozen=True)
class Reply:
    content: dict[str, Any]
    tokens_in: int = 100
    tokens_out: int = 20
    cost_usd: float = 0.0  # the stub is free; a test may script a cost to check sums
    cached_tokens: int | None = None


@dataclass(frozen=True)
class Fail:
    error_class: str
    http_status: int | None = None
    tokens_in: int = 0
    cost_usd: float = 0.0
    retry_after_s: float | None = None
    raw_text: str | None = None

    def __post_init__(self) -> None:
        if self.error_class not in ERROR_CLASSES:
            raise ValueError(f"unknown model error class: {self.error_class}")


class ScriptExhausted(AssertionError):
    """The model was called more often than the script allows."""


class ScriptedModel:
    impl = "stub"

    def __init__(self, script: list[Reply | Fail], name: str = "stub-model") -> None:
        self.name = name
        self._script = list(script)
        self.requests: list[ModelRequest] = []

    @property
    def calls(self) -> int:
        return len(self.requests)

    @property
    def remaining(self) -> int:
        return len(self._script) - len(self.requests)

    def max_cost_usd(self, request: ModelRequest) -> float:
        """The cost of the next scripted step, so a test can script a call over the cap."""
        index = len(self.requests)
        return self._script[index].cost_usd if index < len(self._script) else 0.0

    async def complete(self, request: ModelRequest) -> ModelReply:
        index = len(self.requests)
        self.requests.append(request)
        if index >= len(self._script):
            raise ScriptExhausted(f"call {index + 1} has no scripted step")
        step = self._script[index]
        if isinstance(step, Fail):
            raise ModelError(
                step.error_class,
                http_status=step.http_status,
                tokens_in=step.tokens_in,
                cost_usd=step.cost_usd,
                retry_after_s=step.retry_after_s,
                raw_text=step.raw_text,
            )
        return ModelReply(
            content=dict(step.content),
            tokens_in=step.tokens_in,
            tokens_out=step.tokens_out,
            cost_usd=step.cost_usd,
            cached_tokens=step.cached_tokens,
        )
