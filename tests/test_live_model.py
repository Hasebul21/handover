"""The live model client, driven through a mock HTTP transport. No network, no real key.

Each test names the provider behaviour it fakes and checks the error class the client
gives it. The client never retries: the SDK's own retries are off, so one call is one
HTTP request, and the retry policy lives in `model_call`.
"""

import asyncio
import json

import httpx2
import pytest

from hr_steward.runtime.live_model import (
    NO_DATA_COLLECTION,
    LiveModel,
    ModelSettings,
    SettingsError,
    load_model_settings,
)
from hr_steward.runtime.model import ModelError, ModelRequest

FAKE_KEY = "placeholder-model-key-for-tests"
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["type"],
    "properties": {"type": {"type": "string"}},
}


def settings(**over):
    base = {
        "base_url": "https://router.example.test/api/v1",
        "model": "vendor/model-x",
        "api_key": FAKE_KEY,
        "price_input_per_mtok": 0.10,
        "price_output_per_mtok": 0.50,
    }
    base.update(over)
    return ModelSettings(**base)


def completion(content='{"type": "other"}', finish="stop", usage=None, refusal=None):
    message = {"role": "assistant", "content": content}
    if refusal is not None:
        message["refusal"] = refusal
    return {
        "id": "gen-1",
        "object": "chat.completion",
        "created": 1,
        "model": "vendor/model-x",
        "choices": [{"index": 0, "finish_reason": finish, "message": message}],
        "usage": usage
        or {"prompt_tokens": 120, "completion_tokens": 9, "total_tokens": 129, "cost": 0.0000165},
    }


class FakeProvider:
    """A mock transport that records each request and answers from a list."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def body(self, index=0):
        return json.loads(self.requests[index].content)


def make(provider, **over):
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(provider))
    return LiveModel(settings(**over), http_client=client)


def request(**over):
    base = {
        "messages": [{"role": "system", "content": "Classify."}, {"role": "user", "content": "x"}],
        "schema": SCHEMA,
        "schema_name": "route",
        "max_tokens": 200,
        "prompt_id": "P-ROUTE",
    }
    base.update(over)
    return ModelRequest(**base)


def run(coro):
    return asyncio.run(coro)


def error_of(provider, req=None, **over):
    with pytest.raises(ModelError) as caught:
        run(make(provider, **over).complete(req or request()))
    return caught.value


# --- the request body -------------------------------------------------------------------


def test_the_request_body_denies_data_collection():
    provider = FakeProvider(httpx2.Response(200, json=completion()))
    run(make(provider).complete(request()))
    body = provider.body()
    assert body["provider"]["data_collection"] == "deny"
    assert NO_DATA_COLLECTION == {"data_collection": "deny", "require_parameters": True}
    assert body["provider"] == NO_DATA_COLLECTION


def test_the_request_body_asks_for_strict_structured_output():
    provider = FakeProvider(httpx2.Response(200, json=completion()))
    run(make(provider).complete(request()))
    body = provider.body()
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "route", "strict": True, "schema": SCHEMA},
    }
    assert body["model"] == "vendor/model-x"
    assert body["max_tokens"] == 200
    assert body["messages"] == request().messages


def test_temperature_is_sent_only_when_set():
    provider = FakeProvider(
        httpx2.Response(200, json=completion()), httpx2.Response(200, json=completion())
    )
    run(make(provider).complete(request()))
    assert "temperature" not in provider.body(0)
    run(make(provider, temperature=0.0).complete(request()))
    assert provider.body(1)["temperature"] == 0.0


def test_the_key_goes_only_in_the_authorization_header():
    provider = FakeProvider(httpx2.Response(200, json=completion()))
    run(make(provider).complete(request()))
    sent = provider.requests[0]
    assert sent.headers["authorization"] == f"Bearer {FAKE_KEY}"
    assert FAKE_KEY not in sent.content.decode()
    assert FAKE_KEY not in str(sent.url)


# --- a good reply -------------------------------------------------------------------------


def test_a_good_reply_is_parsed_with_tokens_and_the_provider_cost():
    provider = FakeProvider(httpx2.Response(200, json=completion('{"type": "fund_request"}')))
    reply = run(make(provider).complete(request()))
    assert reply.content == {"type": "fund_request"}
    assert (reply.tokens_in, reply.tokens_out) == (120, 9)
    assert reply.cost_usd == pytest.approx(0.0000165)


def test_without_a_provider_cost_the_cost_comes_from_the_price():
    usage = {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}
    provider = FakeProvider(httpx2.Response(200, json=completion(usage=usage)))
    reply = run(make(provider).complete(request()))
    assert reply.cost_usd == pytest.approx(1000 * 0.10e-6 + 100 * 0.50e-6)


def test_the_most_a_call_can_cost_bounds_input_by_bytes_and_output_by_max_tokens():
    model = make(FakeProvider())
    req = request(max_tokens=300)
    expected = len(req.canonical_bytes()) * 0.10e-6 + 300 * 0.50e-6
    assert model.max_cost_usd(req) == pytest.approx(expected)


# --- failures: one HTTP request each, never retried by the SDK ---------------------------


@pytest.mark.parametrize(
    ("status", "body", "error_class"),
    [
        (401, {"error": {"code": 401, "message": "Invalid credentials"}}, "auth"),
        (402, {"error": {"code": 402, "message": "Insufficient credits"}}, "quota"),
        (
            402,
            {"error": {"code": 402, "message": "Key limit exceeded", "metadata": {"limit": 1}}},
            "spending_limit",
        ),
        (403, {"error": {"code": 403, "message": "Key disabled"}}, "auth"),
        (
            403,
            {"error": {"code": 403, "message": "flagged", "metadata": {"reasons": ["moderation"]}}},
            "refused",
        ),
        (408, {"error": {"code": 408, "message": "timed out"}}, "timeout"),
        (429, {"error": {"code": 429, "message": "slow down"}}, "rate_limit"),
        (500, {"error": {"code": 500, "message": "boom"}}, "provider_5xx"),
        (502, {"error": {"code": 502, "message": "model down"}}, "provider_5xx"),
        (503, {"error": {"code": 503, "message": "no provider"}}, "overloaded"),
        (504, {"error": {"code": 504, "message": "provider timeout"}}, "timeout"),
        (400, {"error": {"code": 400, "message": "bad schema"}}, "bad_request"),
    ],
)
def test_each_http_failure_gets_its_class_after_one_request(status, body, error_class):
    provider = FakeProvider(httpx2.Response(status, json=body))
    error = error_of(provider)
    assert error.error_class == error_class
    assert error.http_status == status
    assert len(provider.requests) == 1  # max_retries=0: the SDK made no retry of its own


def test_a_429_carries_the_wait_the_provider_names():
    provider = FakeProvider(
        httpx2.Response(429, json={"error": {"code": 429}}, headers={"Retry-After": "7"})
    )
    assert error_of(provider).retry_after_s == 7.0


def test_a_429_without_a_wait_has_none():
    provider = FakeProvider(httpx2.Response(429, json={"error": {"code": 429}}))
    assert error_of(provider).retry_after_s is None


def test_a_timeout_is_classed_as_timeout():
    provider = FakeProvider(httpx2.ReadTimeout("slow"))
    assert error_of(provider).error_class == "timeout"
    assert len(provider.requests) == 1


def test_a_connection_failure_is_classed_as_network():
    provider = FakeProvider(httpx2.ConnectError("refused"))
    assert error_of(provider).error_class == "network"


def test_a_reply_cut_off_at_the_limit_is_truncated_and_keeps_its_cost():
    provider = FakeProvider(httpx2.Response(200, json=completion('{"type": "oth', "length")))
    error = error_of(provider)
    assert error.error_class == "truncated"
    assert error.tokens_in == 120
    assert error.cost_usd == pytest.approx(0.0000165)


@pytest.mark.parametrize("content", ["", None, "   "])
def test_an_empty_reply_is_empty(content):
    provider = FakeProvider(httpx2.Response(200, json=completion(content)))
    assert error_of(provider).error_class == "empty"


def test_a_refusal_is_refused():
    provider = FakeProvider(
        httpx2.Response(200, json=completion(None, "content_filter", refusal="I cannot help."))
    )
    assert error_of(provider).error_class == "refused"


def test_a_generation_error_in_a_200_is_a_provider_error():
    provider = FakeProvider(httpx2.Response(200, json=completion("", "error")))
    assert error_of(provider).error_class == "provider_5xx"


@pytest.mark.parametrize(
    "content",
    [
        "Sure! Here is the JSON: {}",
        '```json\n{"type": "other"}\n```',
        "[1, 2]",
        '{"type": "other"',
    ],
)
def test_a_reply_that_is_not_a_json_object_is_schema_invalid_and_keeps_its_text(content):
    provider = FakeProvider(httpx2.Response(200, json=completion(content)))
    error = error_of(provider)
    assert error.error_class == "schema_invalid"
    assert error.raw_text == content  # kept in memory for the repair prompt only


def test_errors_never_carry_the_key():
    provider = FakeProvider(httpx2.Response(401, json={"error": {"message": f"bad {FAKE_KEY}"}}))
    error = error_of(provider)
    assert FAKE_KEY not in str(error)
    assert FAKE_KEY not in repr(error)
    assert FAKE_KEY not in repr(vars(error))


# --- settings -------------------------------------------------------------------------------


def test_settings_never_show_the_key():
    shown = settings()
    assert FAKE_KEY not in repr(shown)
    assert FAKE_KEY not in str(shown)


def test_the_client_turns_sdk_retries_off():
    model = make(FakeProvider())
    assert model.sdk_max_retries == 0


def write_env(tmp_path, **values):
    path = tmp_path / ".env"
    path.write_text("".join(f"{k}={v}\n" for k, v in values.items()))
    return path


GOOD_ENV = {
    "MODEL_BASE_URL": "https://router.example.test/api/v1",
    "MODEL_NAME": "vendor/model-x",
    "MODEL_API_KEY": FAKE_KEY,
    "MODEL_PRICE_INPUT_USD_PER_MTOK": "0.10",
    "MODEL_PRICE_OUTPUT_USD_PER_MTOK": "0.50",
}


def test_settings_load_from_the_env_file(tmp_path, monkeypatch):
    for name in GOOD_ENV:
        monkeypatch.delenv(name, raising=False)
    loaded = load_model_settings(write_env(tmp_path, **GOOD_ENV))
    assert loaded.model == "vendor/model-x"
    assert loaded.api_key.get_secret_value() == FAKE_KEY
    assert loaded.price_output_per_mtok == 0.50
    assert loaded.temperature is None


@pytest.mark.parametrize(
    "missing",
    [
        "MODEL_BASE_URL",
        "MODEL_NAME",
        "MODEL_API_KEY",
        "MODEL_PRICE_INPUT_USD_PER_MTOK",
        "MODEL_PRICE_OUTPUT_USD_PER_MTOK",
    ],
)
def test_a_missing_setting_refuses_without_showing_the_key(tmp_path, monkeypatch, missing):
    for name in GOOD_ENV:
        monkeypatch.delenv(name, raising=False)
    values = {k: v for k, v in GOOD_ENV.items() if k != missing}
    with pytest.raises(SettingsError) as caught:
        load_model_settings(write_env(tmp_path, **values))
    assert missing in str(caught.value)
    assert FAKE_KEY not in str(caught.value)


@pytest.mark.parametrize("price", ["-1", "0", "nan", "free"])
def test_a_bad_price_is_refused(tmp_path, monkeypatch, price):
    for name in GOOD_ENV:
        monkeypatch.delenv(name, raising=False)
    values = {**GOOD_ENV, "MODEL_PRICE_INPUT_USD_PER_MTOK": price}
    with pytest.raises(SettingsError):
        load_model_settings(write_env(tmp_path, **values))


@pytest.mark.parametrize("content", ['{"type": NaN}', '{"type": Infinity}', '{"n": -Infinity}'])
def test_a_reply_with_a_non_standard_number_is_schema_invalid(content):
    provider = FakeProvider(httpx2.Response(200, json=completion(content)))
    assert error_of(provider).error_class == "schema_invalid"
