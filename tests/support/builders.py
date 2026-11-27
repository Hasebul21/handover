"""Builders that keep test setup short."""

from typing import Any

from hr_steward.runtime.dispatcher import Proposal
from hr_steward.runtime.model import ModelRequest
from hr_steward.runtime.run import Run, Runtime
from hr_steward.runtime.stub_model import Fail, Reply, ScriptedModel
from hr_steward.runtime.tools import Adapter, Effect, ToolRegistry

REQUEST_ID = "req-20261201-0001"


def make_run(
    runtime: Runtime,
    tools: dict[str, tuple[Effect, Adapter]] | None = None,
    script: list[Reply | Fail] | None = None,
    **start: Any,
) -> Run:
    registry = ToolRegistry()
    for name, (effect, adapter) in (tools or {}).items():
        registry.register(name, effect, adapter)
    return runtime.start_run(model=ScriptedModel(script or []), tools=registry, **start)


def tool_call(name: str, args: dict[str, Any] | None = None, **fields: Any) -> Proposal:
    base: dict[str, Any] = {
        "reason": "Read the leave balance.",
        "request_id": REQUEST_ID,
        "step": 1,
        "feature": "leave",
        "route": "leave_request",
    }
    base.update(fields)
    return Proposal.tool(name, args if args is not None else {"employee_id": "E006"}, **base)


def model_call(content: str = "Classify this request.", **fields: Any) -> Proposal:
    base: dict[str, Any] = {
        "reason": "Classify the request.",
        "request_id": REQUEST_ID,
        "step": 1,
        "feature": "route",
    }
    base.update(fields)
    request = ModelRequest(messages=[{"role": "user", "content": content}], prompt_id="P-ROUTE")
    return Proposal.model(request, **base)
