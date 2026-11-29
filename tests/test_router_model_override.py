"""The optional router model name: one setting, no fallback, no retry of its own.

`ROUTER_MODEL_NAME` names the model for the routing call only. Unset, the router uses
`MODEL_NAME` like every other call. The tests drive the real live client through a mock HTTP
transport, so no key is used and nothing leaves the machine.
"""

import asyncio
import json
from pathlib import Path

import httpx2
import pytest

from handover.policy.rules import load_rules
from handover.router.prompts import Message, build_route_request
from handover.router.router import route_message
from handover.runtime.live_model import LiveModel, ModelSettings, load_model_settings
from handover.runtime.model import ModelRequest
from handover.runtime.tools import ToolRegistry
from handover.runtime.untrusted import Untrusted

from support.traces import controls, records

SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"
RID = "req-20261201-0001"
DEFAULT_MODEL = "vendor/default-model"
ROUTER_MODEL = "vendor/router-stub"
FAKE_KEY = "placeholder-model-key-for-tests"
ENV = {
    "MODEL_BASE_URL": "https://router.example.test/api/v1",
    "MODEL_NAME": DEFAULT_MODEL,
    "MODEL_API_KEY": FAKE_KEY,
    "MODEL_PRICE_INPUT_USD_PER_MTOK": "0.10",
    "MODEL_PRICE_OUTPUT_USD_PER_MTOK": "0.50",
}
ROUTE_REPLY = {
    "type": "leave_request",
    "confidence": 0.95,
    "intent_count": 1,
    "signals": ["mentions_leave"],
    "injection_suspected": False,
}


def completion(content: dict | str) -> httpx2.Response:
    text = content if isinstance(content, str) else json.dumps(content)
    body = {
        "id": "gen-1",
        "object": "chat.completion",
        "created": 1,
        "model": "whatever",
        "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 9, "total_tokens": 109},
    }
    return httpx2.Response(200, json=body)


class Provider:
    """A mock transport that records each request body and answers from a list."""

    def __init__(self, *answers: httpx2.Response) -> None:
        self.answers = list(answers)
        self.bodies: list[dict] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.bodies.append(json.loads(request.content))
        return self.answers.pop(0)

    @property
    def models(self) -> list[str]:
        return [b["model"] for b in self.bodies]


def live(provider: Provider, **over) -> LiveModel:
    settings = ModelSettings(
        base_url=ENV["MODEL_BASE_URL"],
        model=DEFAULT_MODEL,
        api_key=FAKE_KEY,
        price_input_per_mtok=0.10,
        price_output_per_mtok=0.50,
        **over,
    )
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(provider))
    return LiveModel(settings, http_client=client)


def write_env(tmp_path: Path, **extra: str) -> Path:
    path = tmp_path / ".env"
    path.write_text("".join(f"{k}={v}\n" for k, v in {**ENV, **extra}.items()))
    return path


def clear_env(monkeypatch) -> None:
    for name in [*ENV, "ROUTER_MODEL_NAME"]:
        monkeypatch.delenv(name, raising=False)


def message(body: str = "Annual leave 14 December. E006.") -> Message:
    return Message(
        channel="inbox:hr-requests@acme.example", body=Untrusted(body), subject=Untrusted("Leave")
    )


async def no_sleep(seconds):
    return None


def route_with(runtime, model: LiveModel):
    rules = load_rules(SHIPPED)
    run = runtime.start_run(model=model, tools=ToolRegistry(), rules=rules)
    decision = asyncio.run(
        route_message(run.dispatcher, message(), rules, request_id=RID, sleep=no_sleep)
    )
    run.finish()
    return decision, records(run.trace_path)


def proposed_models(recs: list[dict]) -> list[str]:
    return [r["name"] for r in recs if r["type"] == "call" and r.get("state") == "proposed"]


# --- the setting ----------------------------------------------------------------------------


def test_the_setting_is_read_from_the_env_file(tmp_path, monkeypatch):
    clear_env(monkeypatch)
    loaded = load_model_settings(write_env(tmp_path, ROUTER_MODEL_NAME=ROUTER_MODEL))
    assert loaded.router_model == ROUTER_MODEL
    assert loaded.model == DEFAULT_MODEL


def test_the_setting_is_read_from_the_process_environment(tmp_path, monkeypatch):
    clear_env(monkeypatch)
    monkeypatch.setenv("ROUTER_MODEL_NAME", ROUTER_MODEL)
    assert load_model_settings(write_env(tmp_path)).router_model == ROUTER_MODEL


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_an_unset_or_blank_setting_means_no_override(tmp_path, monkeypatch, raw):
    clear_env(monkeypatch)
    extra = {} if raw is None else {"ROUTER_MODEL_NAME": raw}
    assert load_model_settings(write_env(tmp_path, **extra)).router_model is None


def test_the_setting_is_not_required(tmp_path, monkeypatch):
    clear_env(monkeypatch)
    load_model_settings(write_env(tmp_path))  # raises SettingsError if it were required


# --- the router call ------------------------------------------------------------------------


def test_the_router_call_names_the_override_in_the_trace_and_on_the_wire(runtime):
    provider = Provider(completion(ROUTE_REPLY))
    decision, recs = route_with(runtime, live(provider, router_model=ROUTER_MODEL))
    assert decision.kind == "routed"
    assert provider.models == [ROUTER_MODEL]
    assert proposed_models(recs) == [ROUTER_MODEL]
    assert controls(recs, "route")[0]["decided_by"] == "model"


def test_the_router_call_uses_the_default_model_when_the_setting_is_unset(runtime):
    provider = Provider(completion(ROUTE_REPLY))
    decision, recs = route_with(runtime, live(provider))
    assert decision.kind == "routed"
    assert provider.models == [DEFAULT_MODEL]
    assert proposed_models(recs) == [DEFAULT_MODEL]


def test_the_default_model_does_not_appear_when_the_override_is_set(runtime):
    provider = Provider(completion(ROUTE_REPLY))
    _, recs = route_with(runtime, live(provider, router_model=ROUTER_MODEL))
    assert DEFAULT_MODEL not in json.dumps(recs)


def test_a_schema_repair_of_the_router_call_keeps_the_override(runtime):
    provider = Provider(completion({"type": "leave_request"}), completion(ROUTE_REPLY))
    decision, recs = route_with(runtime, live(provider, router_model=ROUTER_MODEL))
    assert decision.kind == "routed"
    assert provider.models == [ROUTER_MODEL, ROUTER_MODEL]
    assert proposed_models(recs) == [ROUTER_MODEL, ROUTER_MODEL]


def test_a_failed_router_call_adds_no_fallback_model(runtime):
    provider = Provider(httpx2.Response(400, json={"error": {"message": "bad model"}}))
    decision, recs = route_with(runtime, live(provider, router_model=ROUTER_MODEL))
    assert decision.kind == "failed"
    assert provider.models == [ROUTER_MODEL]  # one request: no retry, no second model
    assert set(proposed_models(recs)) == {ROUTER_MODEL}


# --- the request ----------------------------------------------------------------------------


def test_a_request_without_a_model_goes_to_the_default_model():
    provider = Provider(completion({"type": "other"}))
    model = live(provider, router_model=ROUTER_MODEL)
    asyncio.run(model.complete(ModelRequest(messages=[{"role": "user", "content": "hi"}])))
    assert provider.models == [DEFAULT_MODEL]


def test_a_request_with_a_model_goes_to_that_model():
    provider = Provider(completion({"type": "other"}))
    model = live(provider)
    request = ModelRequest(messages=[{"role": "user", "content": "hi"}], model=ROUTER_MODEL)
    asyncio.run(model.complete(request))
    assert provider.models == [ROUTER_MODEL]


def test_the_model_name_is_not_part_of_the_prompt_hash():
    plain = build_route_request(message(), "NONCE")
    named = ModelRequest(**{**plain.__dict__, "model": ROUTER_MODEL})
    assert plain.canonical_bytes() == named.canonical_bytes()
