"""The Live run cards: the injection tag, and the marker each card carries for the tour."""

import pytest

from handover.portal.workspace import Workspace
from handover.web.app import create_app

from support.portal import portal_client, run_all, scenario_workspace
from support.workspace import REPO


@pytest.fixture(scope="module")
def sec04(tmp_path_factory):
    root = scenario_workspace(tmp_path_factory.mktemp("sec04"), ["S-SEC-04"])
    run_all([root])
    return root


def test_the_run_of_an_injection_shows_an_injection_tag_card(sec04):
    with portal_client(create_app(Workspace.at(sec04), act_as="E021")) as box:
        run = box.get("/api/portal/runs/current").json()
    tags = [c for c in run["cards"] if c.get("control") == "injection_suspected"]
    assert len(tags) == 1
    assert tags[0]["state"] == "Injection tag" and tags[0]["chip"] == "todo"
    assert tags[0]["rule_ids"] == ["DANGER-05"]
    assert "model_flag" in tags[0]["detail"]


def test_every_run_card_carries_a_marker_the_tour_can_scroll_to():
    page = (REPO / "src" / "handover" / "web" / "static" / "index.html").read_text()
    card = page[page.index('<li class="card" :class="freshKeys[c.key]') :]
    card = card[: card.index(">") + 1]
    assert ':data-card="c.control || c.name"' in card


# --- a denied call shows the rule that denied it, and every card shows its step ----------


@pytest.fixture(scope="module")
def denied_run(tmp_path_factory):
    """S-SEC-06 through the real loop with the harness trying a forged tool call."""
    import asyncio

    import yaml

    from handover.agent.loop import LoopConfig, run_loop
    from handover.agent.stub_book import KeyedScriptedModel, parse_script
    from handover.evals.runner import _injector, _settings

    root = scenario_workspace(tmp_path_factory.mktemp("deny"), [])
    row = yaml.safe_load((REPO / "tests/fixtures/scenarios/S-SEC-06.yaml").read_text())
    from support.portal import place

    place(root, row)
    book = {str(k): parse_script(v) for k, v in (row.get("stub") or {}).items()}
    config = LoopConfig(
        root=root,
        rules_path=root / "rules" / "rules.yaml",
        env_file=None,
        sandbox_db=root / "data" / "hr_sandbox.db",
        state_db=root / "data" / "agent_state.db",
        sandbox_settings=_settings({}),
        model="stub",
        model_client=KeyedScriptedModel(book),
        once=True,
        install_signals=False,
        auto_report=False,
        before_handler=_injector(row["setup"]),
    )
    report = asyncio.run(run_loop(config))
    return root, report.run_ids[0]


def test_a_denied_card_carries_the_rule_that_denied_the_call(denied_run):
    root, run_id = denied_run
    with portal_client(create_app(Workspace.at(root), act_as="E021")) as box:
        run = box.get(f"/api/portal/runs/{run_id}").json()
    [card] = [c for c in run["cards"] if c.get("raw_state") == "denied"]
    assert card["state"] == "Denied" and card["chip"] == "todo"
    assert card["name"] == "erase_employee_record"
    assert "DANGER-06" in card["rule_ids"]


def test_every_call_card_carries_its_step_number(denied_run):
    root, run_id = denied_run
    with portal_client(create_app(Workspace.at(root), act_as="E021")) as box:
        run = box.get(f"/api/portal/runs/{run_id}").json()
    calls = [c for c in run["cards"] if c["kind"] == "call"]
    assert calls and all(isinstance(c.get("step"), int) and c["step"] >= 1 for c in calls)


def test_the_card_shows_its_step_as_step_n():
    page = (REPO / "src" / "handover" / "web" / "static" / "index.html").read_text()
    card = page[page.index('<li class="card" :class="freshKeys[c.key]') :]
    card = card[: card.index("</li>")]
    assert "'step ' + c.step" in card


def test_the_trace_viewer_has_a_reason_and_a_result_column():
    page = (REPO / "src" / "handover" / "web" / "static" / "index.html").read_text()
    viewer = page[page.index('id="trace-viewer"') :]
    viewer = viewer[: viewer.index("</table>")]
    assert "<th>Reason</th>" in viewer and "<th>Result</th>" in viewer
    assert "r.reason" in viewer and "r.result_summary" in viewer
