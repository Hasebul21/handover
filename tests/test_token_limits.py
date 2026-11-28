"""The output limits of the routing and extraction prompts leave room for hidden reasoning.

The live model sometimes spends tokens on reasoning that count against `max_tokens`. On
November 29, 2026 a routing call used up to 376 completion tokens (318 of them reasoning)
and an extraction call up to 371, against limits of 200 and 400. A call that hit its limit
came back empty with finish reason `length`, so the request lost an attempt. When the doubled
retry also ran out, the request ended `failed` with cause `model_unavailable`.

The provider here is a mock that spends a fixed number of hidden tokens first, then the
reply, and answers `length` when the sum is over the limit in the request body.
"""

import asyncio
import json

import httpx2

from handover.router.prompts import (
    EXTRACT_MAX_TOKENS,
    EXTRACTION_TASKS,
    ROUTE_MAX_TOKENS,
    Message,
    build_extract_request,
    build_route_request,
)
from handover.router.schemas import EXTRACTION_SCHEMAS
from handover.runtime.live_model import LiveModel, ModelSettings
from handover.runtime.untrusted import Untrusted

CONTROL_TEST = "model-token-limits"
MOST_COMPLETION_TOKENS_SEEN = 376  # a routing call, 318 of them reasoning
REPLY_TOKENS = 58
HIDDEN_TOKENS = MOST_COMPLETION_TOKENS_SEEN - REPLY_TOKENS


class ReasoningProvider:
    """Answers `length` with no content when the hidden tokens and the reply do not fit."""

    def __init__(self, reply: dict):
        self.reply = reply
        self.finishes: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        limit = json.loads(request.content)["max_tokens"]
        fits = HIDDEN_TOKENS + REPLY_TOKENS <= limit
        self.finishes.append("stop" if fits else "length")
        content = json.dumps(self.reply) if fits else ""
        used = HIDDEN_TOKENS + REPLY_TOKENS if fits else limit
        return httpx2.Response(
            200,
            json={
                "id": "gen-1",
                "object": "chat.completion",
                "created": 1,
                "model": "vendor/model-x",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop" if fits else "length",
                        "message": {"role": "assistant", "content": content},
                    }
                ],
                "usage": {
                    "prompt_tokens": 2500,
                    "completion_tokens": used,
                    "total_tokens": 2500 + used,
                    "cost": 0.0004,
                },
            },
        )


def live(provider) -> LiveModel:
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(provider))
    settings = ModelSettings(
        base_url="https://router.example.test/api/v1",
        model="vendor/model-x",
        api_key="placeholder-model-key-for-tests",
        price_input_per_mtok=0.10,
        price_output_per_mtok=0.50,
    )
    return LiveModel(settings, http_client=client)


def message() -> Message:
    return Message(
        channel="chat:hr", body=Untrusted("I need a day off on Monday."), subject=Untrusted("Leave")
    )


def test_the_limits_are_more_than_twice_the_most_tokens_a_call_has_used():
    assert ROUTE_MAX_TOKENS >= 2 * MOST_COMPLETION_TOKENS_SEEN
    assert EXTRACT_MAX_TOKENS >= 2 * MOST_COMPLETION_TOKENS_SEEN


def test_a_routing_call_that_spends_the_most_seen_tokens_is_answered_first_time():
    provider = ReasoningProvider({"type": "other", "confidence": 0.9})
    asyncio.run(live(provider).complete(build_route_request(message())))
    assert provider.finishes == ["stop"]


def test_every_extraction_call_that_spends_the_most_seen_tokens_is_answered_first_time():
    assert EXTRACTION_TASKS, "no extraction task found"
    for name, task in EXTRACTION_TASKS.items():
        provider = ReasoningProvider({"employee_id_claimed": None})
        request = build_extract_request(task, EXTRACTION_SCHEMAS[name], message())
        asyncio.run(live(provider).complete(request))
        assert provider.finishes == ["stop"], name
