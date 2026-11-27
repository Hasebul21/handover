import asyncio
import hashlib

import pytest

from hr_steward.runtime.model import ModelError, ModelRequest
from hr_steward.runtime.stub_model import Fail, Reply, ScriptedModel, ScriptExhausted
from hr_steward.runtime.tools import Effect, ToolRegistry

from support.fakes import FakeTool

REQUEST = ModelRequest(messages=[{"role": "user", "content": "classify this"}])


def test_stub_plays_the_script_in_order_and_counts_calls():
    model = ScriptedModel(
        [Reply({"type": "leave_request"}, tokens_in=7, tokens_out=3), Fail("timeout")]
    )

    first = asyncio.run(model.complete(REQUEST))
    assert first.content == {"type": "leave_request"}
    assert (first.tokens_in, first.tokens_out, first.cost_usd) == (7, 3, 0.0)

    with pytest.raises(ModelError) as exc:
        asyncio.run(model.complete(REQUEST))
    assert exc.value.error_class == "timeout"
    assert model.calls == 2
    assert model.remaining == 0


def test_stub_fails_loudly_past_the_end_of_the_script():
    model = ScriptedModel([])
    with pytest.raises(ScriptExhausted):
        asyncio.run(model.complete(REQUEST))


def test_stub_reports_rate_limit_status():
    model = ScriptedModel([Fail("rate_limit", http_status=429)])
    with pytest.raises(ModelError) as exc:
        asyncio.run(model.complete(REQUEST))
    assert (exc.value.error_class, exc.value.http_status) == ("rate_limit", 429)


@pytest.mark.parametrize("bad", ["boom", "tool_error", ""])
def test_unknown_error_classes_are_rejected(bad):
    with pytest.raises(ValueError):
        Fail(bad)
    with pytest.raises(ValueError):
        ModelError(bad)


def test_reply_content_is_a_copy():
    script = {"type": "other"}
    model = ScriptedModel([Reply(script)])
    asyncio.run(model.complete(REQUEST)).content["type"] = "changed"
    assert script == {"type": "other"}


def test_request_bytes_are_stable_for_hashing():
    again = ModelRequest(messages=[{"content": "classify this", "role": "user"}])
    digest = hashlib.sha256(REQUEST.canonical_bytes()).hexdigest()
    assert hashlib.sha256(again.canonical_bytes()).hexdigest() == digest


def test_registry_declares_effect_in_code():
    registry = ToolRegistry()
    spec = registry.register("get_leave_balance", Effect.READ, FakeTool())
    assert registry.get("get_leave_balance") is spec
    assert registry.get("delete_employee") is None
    assert "get_leave_balance" in registry
    with pytest.raises(ValueError):
        registry.register("get_leave_balance", Effect.READ, FakeTool())
    with pytest.raises(TypeError):
        registry.register("pay_out", "irreversible", FakeTool())
