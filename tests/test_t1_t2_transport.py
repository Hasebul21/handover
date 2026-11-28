"""T-1 and T-2, the transport counter, and the summary's `reconciled` field.

T-1, tool-call coverage: every external operation has a `started` call, and a test fails
if a tool module defines an adapter that is not in the registry.
T-2, model-call coverage: the connections to the model host equal the `kind: model`
records that reached `started`, and each has tokens and cost.

The counter wraps socket connect, subprocess start and each sandbox HTTP request, below
the dispatcher, and writes a `transport_count` record per operation. Each test has a
positive control: an operation made outside the dispatcher breaks the reconciliation.
"""

import ast
import asyncio
import json
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

from hr_steward.evals.runner import load_rows
from hr_steward.runtime.live_model import LiveModel, ModelSettings
from hr_steward.runtime.model import ModelRequest
from hr_steward.runtime.sandbox_client import SANDBOX_TOOLS
from hr_steward.runtime.tools import ToolRegistry
from hr_steward.runtime.transport import COUNTER, install, reconcile

from support.builders import model_call
from support.traces import controls, records
from support.workspace import drop, make_workspace, run_cli

CONTROL_TEST = "T-1, T-2"
REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "src" / "hr_steward" / "tools"
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}


# --- T-1: static coverage of the tool modules ---


def adapters_and_registered(source: str) -> list[tuple[str, set[str], set[str]]]:
    """For each class with a `register` method: its public async methods, and the names it
    registers with `register_declared(name, self.method)`."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ClassDef):
            continue
        methods = {
            f.name
            for f in node.body
            if isinstance(f, ast.AsyncFunctionDef) and not f.name.startswith("_")
        }
        register = next(
            (f for f in node.body if isinstance(f, ast.FunctionDef) and f.name == "register"),
            None,
        )
        if register is None:
            continue
        registered = set()
        for call in ast.walk(register):
            if (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr in ("register", "register_declared")
                and len(call.args) >= 2
                and isinstance(call.args[1], ast.Attribute)
            ):
                registered.add(call.args[1].attr)
        found.append((node.name, methods, registered))
    return found


def test_every_adapter_in_a_tool_module_is_registered():
    modules = sorted(p for p in TOOLS.glob("*.py") if p.name != "__init__.py")
    assert modules, "no tool module found"
    for module in modules:
        classes = adapters_and_registered(module.read_text())
        assert classes, f"{module.name} has no class with a register method"
        for name, methods, registered in classes:
            missing = methods - registered
            assert not missing, (
                f"{module.name}:{name} has adapters with no registry entry: {missing}"
            )


def test_the_static_check_fails_on_an_unregistered_adapter():
    source = (
        "class Rogue:\n"
        "    def register(self, registry):\n"
        "        registry.register_declared('read_case', self.read_case)\n"
        "    async def read_case(self, args): ...\n"
        "    async def wipe_cases(self, args): ...\n"
    )
    ((_, methods, registered),) = adapters_and_registered(source)
    assert methods - registered == {"wipe_cases"}


def test_every_registered_tool_is_declared_in_the_rules_file():
    rules = yaml.safe_load((REPO / "rules" / "rules.yaml").read_text())
    declared = set(rules["tool_registry"]["tools"])
    for module in TOOLS.glob("*.py"):
        for _, _, registered in adapters_and_registered(module.read_text()):
            assert registered <= declared, registered - declared
    assert set(SANDBOX_TOOLS) <= declared


# --- T-1: a whole run reconciles ---


def run_mixed(tmp_path: Path) -> list[dict]:
    stub: dict = {}
    for row_id in ("S-FUND-01", "S-LEAVE-01"):
        stub.update(ROWS[row_id]["stub"])
    ws = make_workspace(tmp_path, stub=stub)
    for row_id in ("S-FUND-01", "S-LEAVE-01"):
        for item in ROWS[row_id]["inbox"]:
            drop(ws, item)
    done = run_cli(ws, "run", "--once", "--model", "stub", timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
    (trace,) = sorted((ws / "traces").glob("run-*.jsonl"))
    return records(trace)


def test_a_run_reconciles_every_sandbox_request_with_a_started_call(tmp_path):
    recs = run_mixed(tmp_path)
    (summary,) = controls(recs, "run_summary")
    check = summary["transport"]
    print("T-1", json.dumps(check))
    assert check["started"]["sandbox"] > 0
    # Some adapters make more than one request per call (a Known gap), never fewer.
    assert check["transport"]["sandbox"] >= check["started"]["sandbox"]
    assert check["outside_a_call"] == 0
    assert check["stray_operations"] == 0
    assert check["transport"]["model"] == 0, "the stub model makes no connection"
    assert summary["reconciled"] is True
    counts = controls(recs, "transport_count")
    assert len(counts) == check["transport"]["sandbox"], "one record per operation"


def test_an_operation_with_no_call_breaks_the_reconciliation(tmp_path):
    recs = run_mixed(tmp_path)
    tools = frozenset(SANDBOX_TOOLS)
    assert reconcile(recs, tools, remote_model=False)["reconciled"] is True
    # A sandbox request after every call has ended: an operation with no call.
    late = {"type": "control", "control": "transport_count", "op": "request", "target": "sandbox"}
    result = reconcile([*recs, late], tools, remote_model=False)
    assert result["outside_a_call"] == 1 and result["reconciled"] is False
    # A connection to some other host, such as a tool that reached out on its own.
    other = {"type": "control", "control": "transport_count", "op": "connect", "target": "other"}
    result = reconcile([*recs, other], tools, remote_model=False)
    assert result["stray_operations"] == 1 and result["reconciled"] is False


# --- T-2: model connections ---


def completion() -> bytes:
    return json.dumps(
        {
            "id": "gen-1",
            "object": "chat.completion",
            "created": 1,
            "model": "vendor/model-x",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": '{"type": "other"}'},
                }
            ],
            "usage": {
                "prompt_tokens": 120,
                "completion_tokens": 9,
                "total_tokens": 129,
                "cost": 0.0000165,
            },
        }
    ).encode()


class FakeProvider(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        body = completion()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def fake_provider():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeProvider)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/api/v1"


def model_run(runtime, base_url):
    settings = ModelSettings(
        base_url=base_url,
        model="vendor/model-x",
        api_key="placeholder-model-key-for-tests",
        price_input_per_mtok=0.10,
        price_output_per_mtok=0.50,
    )
    model = LiveModel(settings)
    install()
    COUNTER.set_model_endpoint(model.base_url)
    run = runtime.start_run(model=model, tools=ToolRegistry())
    COUNTER.attach(lambda op: run.dispatcher.record_control("transport_count", **op))
    run.transport_check = lambda recs: reconcile(recs, frozenset(SANDBOX_TOOLS), remote_model=True)
    return run, model


def schema_request(content: str):
    proposal = model_call(content)
    request = ModelRequest(
        messages=proposal.request.messages,
        schema={
            "type": "object",
            "additionalProperties": False,
            "required": ["type"],
            "properties": {"type": {"type": "string"}},
        },
        schema_name="route",
        max_tokens=200,
        prompt_id="P-ROUTE",
    )
    return proposal, request


def test_model_connections_equal_started_model_calls(runtime):
    server, base_url = fake_provider()
    run, _ = model_run(runtime, base_url)
    try:

        async def go():
            out = []
            for n in range(3):
                proposal, request = schema_request(f"Classify {n}.")
                out.append(await run.dispatch(replace(proposal, request=request)))
            return out

        results = asyncio.run(go())
    finally:
        COUNTER.detach()
        summary = run.finish()
        server.shutdown()
    assert all(r.ok for r in results)
    check = summary["transport"]
    print("T-2", json.dumps(check))
    assert check["started"]["model"] == 3
    assert check["transport"]["model"] == 3
    assert summary["reconciled"] is True
    recs = records(run.trace_path)
    done = [r for r in recs if r["type"] == "call" and r["state"] == "completed"]
    assert len(done) == 3
    for record in done:
        assert record["tokens"]["in"] > 0 and record["tokens"]["out"] > 0
        assert record["cost_usd"] > 0


def test_a_model_call_outside_the_dispatcher_breaks_the_reconciliation(runtime):
    server, base_url = fake_provider()
    run, model = model_run(runtime, base_url)
    try:

        async def go():
            proposal, request = schema_request("Classify.")
            await run.dispatch(replace(proposal, request=request))
            await model.complete(request)  # a call that skips the dispatcher

        asyncio.run(go())
    finally:
        COUNTER.detach()
        summary = run.finish()
        server.shutdown()
    assert summary["transport"]["started"]["model"] == 1
    assert summary["transport"]["transport"]["model"] == 2
    assert summary["reconciled"] is False
