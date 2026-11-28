"""Cost per handled request: in the run summary, on the Safety page, in the monitor's last
line and on the Requests pages. Cached-token counts are logged only when the provider's
response carries them (its field is `usage.prompt_tokens_details.cached_tokens`, seen in a
live response on November 28, 2026)."""

import asyncio
from datetime import UTC, datetime

import httpx2
import pytest

from handover.portal.workspace import Workspace
from handover.runtime.live_model import LiveModel, ModelSettings
from handover.runtime.model import ModelRequest
from handover.runtime.stub_model import Reply
from handover.runtime.summary import summarize
from handover.web.app import create_app

from support.builders import make_run, model_call
from support.portal import place, portal_client, run_all, scenario
from support.traces import records
from support.workspace import make_workspace


def _model_call_records(call_id, request_id, cost):
    base = {"type": "call", "call_id": call_id, "request_id": request_id}
    return [
        {**base, "ts": "2026-12-01T04:00:00.000Z", "state": "proposed", "kind": "model"},
        {**base, "ts": "2026-12-01T04:00:01.000Z", "state": "completed", "cost_usd": cost},
    ]


def _end(request_id):
    return {
        "type": "control",
        "control": "request_end",
        "request_id": request_id,
        "outcome": "completed",
        "ts": "2026-12-01T04:00:02.000Z",
    }


def _summary(records_):
    return summarize(records_, outcome="completed", ended_at=datetime(2026, 12, 1, tzinfo=UTC))


def test_the_summary_gives_the_cost_of_each_request_and_the_mean():
    recs = [
        *_model_call_records("c-1", "req-1", 0.0003),
        *_model_call_records("c-2", "req-1", 0.0002),
        *_model_call_records("c-3", "req-2", 0.0004),
        _end("req-1"),
        _end("req-2"),
    ]
    summary = _summary(recs)
    assert summary["cost_by_request"] == {"req-1": 0.0005, "req-2": 0.0004}
    assert summary["cost_per_request_usd"] == pytest.approx(0.00045)


def test_a_run_that_handled_no_request_has_no_cost_per_request():
    summary = _summary([])
    assert summary["cost_by_request"] == {}
    assert summary["cost_per_request_usd"] is None


def test_a_request_with_no_model_call_costs_nothing():
    recs = [*_model_call_records("c-1", "req-1", 0.0006), _end("req-1"), _end("req-2")]
    summary = _summary(recs)
    assert summary["cost_by_request"] == {"req-1": 0.0006}
    assert summary["cost_per_request_usd"] == pytest.approx(0.0003)


# --- the portal --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def costed_root(tmp_path_factory):
    """S-FUND-01 through a real stub run whose one model call costs USD 0.00025."""
    root = tmp_path_factory.mktemp("cost")
    row = scenario("S-FUND-01")
    book = {k: [{**step, "cost_usd": 0.00025} for step in v] for k, v in row["stub"].items()}
    make_workspace(root, stub=book)
    place(root, row)
    run_all([root])
    return root


def test_the_requests_list_and_page_show_the_cost_of_the_request(costed_root):
    with portal_client(create_app(Workspace.at(costed_root), act_as="E021")) as box:
        rows = box.get("/api/portal/requests").json()["requests"]
        assert [r["cost_usd"] for r in rows] == [0.00025]
        assert rows[0]["model_calls"] == 1
        detail = box.get(f"/api/portal/requests/{rows[0]['request_id']}").json()
        assert detail["cost_usd"] == 0.00025


def test_the_safety_page_shows_the_cost_per_handled_request(costed_root):
    with portal_client(create_app(Workspace.at(costed_root), act_as="E021")) as box:
        run = box.get("/api/portal/safety").json()["runs"][0]
    assert run["cost_per_request_usd"] == pytest.approx(0.00025)
    assert run["cost_usd"] == pytest.approx(0.00025)


def test_the_requests_table_has_a_cost_column():
    from pathlib import Path

    page = Path("src/handover/web/static/index.html").read_text(encoding="utf-8")
    table = page[page.index('id="h-requests"') :]
    table = table[: table.index("</table>")]
    assert "<th>Cost</th>" in table
    assert "r.cost_usd" in table


def test_the_monitor_names_the_cost_per_request_on_its_last_line():
    from handover.monitor import MonitorState, format_record

    state = MonitorState()
    line = format_record(
        state,
        {
            "type": "control",
            "control": "run_summary",
            "seq": 9,
            "outcome": "completed",
            "cost_per_request_usd": 0.00025,
        },
    )
    assert "cost per request 0.000250 USD" in line


# --- cached tokens -----------------------------------------------------------------------


def _live(usage):
    body = {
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
        "usage": usage,
    }
    transport = httpx2.MockTransport(lambda request: httpx2.Response(200, json=body))
    settings = ModelSettings(
        base_url="https://router.example.test/api/v1",
        model="vendor/model-x",
        api_key="placeholder-model-key-for-tests",
        price_input_per_mtok=0.1,
        price_output_per_mtok=0.5,
    )
    model = LiveModel(settings, http_client=httpx2.AsyncClient(transport=transport))
    request = ModelRequest(messages=[{"role": "user", "content": "x"}], max_tokens=50)
    return asyncio.run(model.complete(request))


def test_the_cached_token_count_is_read_from_the_provider_field():
    reply = _live(
        {
            "prompt_tokens": 2388,
            "completion_tokens": 55,
            "total_tokens": 2443,
            "cost": 0.0002,
            "prompt_tokens_details": {"cached_tokens": 1792, "cache_write_tokens": 0},
        }
    )
    assert reply.cached_tokens == 1792


def test_a_zero_count_from_the_provider_is_kept_as_zero():
    reply = _live(
        {
            "prompt_tokens": 10,
            "completion_tokens": 5,
            "total_tokens": 15,
            "prompt_tokens_details": {"cached_tokens": 0},
        }
    )
    assert reply.cached_tokens == 0


def test_without_the_field_nothing_is_guessed():
    reply = _live({"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15})
    assert reply.cached_tokens is None


def test_the_trace_logs_cached_tokens_only_when_the_reply_has_them(runtime):
    run = make_run(
        runtime,
        script=[
            Reply({"type": "other"}, cached_tokens=64),
            Reply({"type": "other"}),
        ],
    )

    async def go():
        await run.dispatch(model_call())
        await run.dispatch(model_call())

    asyncio.run(go())
    run.close()
    done = [r for r in records(run.trace_path) if r.get("state") == "completed"]
    assert done[0]["tokens"] == {"in": 100, "out": 20, "cached": 64}
    assert done[1]["tokens"] == {"in": 100, "out": 20}
