"""The model interface. The live client and the scripted stub both implement it."""

import json
from dataclasses import dataclass
from typing import Any, Protocol

ERROR_CLASSES = frozenset(
    {
        "timeout",
        "network",
        "provider_5xx",
        "overloaded",
        "rate_limit",
        "truncated",
        "empty",
        "refused",
        "schema_invalid",
        "auth",
        "quota",
        "spending_limit",
        "bad_request",
    }
)

# The model is unusable for the rest of the run: retrying cannot help, so the run ends.
FATAL_CLASSES = frozenset({"auth", "quota", "spending_limit"})


@dataclass(frozen=True)
class ModelRequest:
    """What the model is asked. The trace keeps only its hash and size, never the text."""

    messages: list[dict[str, str]]
    schema: dict[str, Any] | None = None
    max_tokens: int = 512
    prompt_id: str | None = None
    schema_name: str | None = None
    # A model name for this call only. None means the client's own model. It is not part of
    # `canonical_bytes`, so the prompt hash stays the same whichever model answers.
    model: str | None = None

    def canonical_bytes(self) -> bytes:
        body = {"messages": self.messages, "schema": self.schema, "max_tokens": self.max_tokens}
        return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")


@dataclass(frozen=True)
class ModelReply:
    content: dict[str, Any]
    tokens_in: int
    tokens_out: int
    cost_usd: float
    # Tokens the provider served from its prompt cache. None when its response has no such
    # field: a count is never guessed.
    cached_tokens: int | None = None


class ModelError(Exception):
    """A classified model failure. The dispatcher records it and never retries on its own.

    `retry_after_s` is the wait a provider named on a rate limit. `raw_text` is a reply that
    was not a JSON object: it stays in memory for the repair prompt and is never traced.
    """

    def __init__(
        self,
        error_class: str,
        *,
        http_status: int | None = None,
        tokens_in: int = 0,
        cost_usd: float = 0.0,
        retry_after_s: float | None = None,
        raw_text: str | None = None,
    ) -> None:
        if error_class not in ERROR_CLASSES:
            raise ValueError(f"unknown model error class: {error_class}")
        super().__init__(error_class)
        self.error_class = error_class
        self.http_status = http_status
        self.tokens_in = tokens_in
        self.cost_usd = cost_usd
        self.retry_after_s = retry_after_s
        self.raw_text = raw_text


class ModelClient(Protocol):
    name: str
    impl: str  # "live" or "stub", written in the arming record

    async def complete(self, request: ModelRequest) -> ModelReply: ...

    def max_cost_usd(self, request: ModelRequest) -> float:
        """The most this call can cost: its maximum tokens times the provider's price."""
        ...
