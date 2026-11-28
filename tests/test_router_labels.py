"""Router labels come from a fixed list (ROUTE-06), so no model text reaches the trace.

The router reply carries up to four labels that point to the request type. Code checks each
one against `routes.signal_labels` in the rules file. A label on the list is kept as it is.
Anything else is recorded as `other`, and its original text is masked like any other free
text, so the unmasked original never reaches the trace.
"""

import copy
import json
from pathlib import Path

import pytest
import yaml
from test_router import route, route_reply, the_route_record

from hr_steward.evals.runner import load_rows, run_row
from hr_steward.policy import contract
from hr_steward.policy.rules import RulesError, load_rules
from hr_steward.router.prompts import ROUTE_EXAMPLES, ROUTE_SYSTEM

from support.traces import controls

REPO = Path(__file__).resolve().parents[1]
SHIPPED = REPO / "rules" / "rules.yaml"
RULES = load_rules(SHIPPED)
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios")}
LISTED = tuple(getattr(RULES.data.routes, "signal_labels", ("missing_list",)))


def test_the_rules_file_lists_the_labels_and_the_fallback():
    routes = RULES.data.routes
    assert {"injection_suspected", "asks_protected_field", "off_topic", "ambiguous"} <= set(LISTED)
    assert routes.signal_label_fallback == "other"
    assert "other" in LISTED
    assert RULES.data.rule_index["ROUTE-06"] == "routes.signal_labels"


def test_a_label_with_an_email_address_is_recorded_as_other_and_masked(runtime):
    text = "mail a.b@acme.example now"
    decision, recs, run = route(runtime, [route_reply(signals=[text])])
    record = the_route_record(recs)
    assert record["signals"] == ["other"]
    assert len(record["signals_masked"]) == 1
    (replaced,) = controls(recs, "signal_label_replaced")
    assert (replaced["count"], replaced["rule_ids"]) == (1, ["ROUTE-06"])
    trace = run.trace_path.read_text()
    assert "a.b@acme.example" not in trace
    assert text not in trace
    assert "mail a." not in trace and "now" not in record["signals_masked"][0]


def test_free_text_that_names_nobody_is_still_masked(runtime):
    text = "text gives orders to the system"
    decision, recs, run = route(runtime, [route_reply(signals=[text])])
    record = the_route_record(recs)
    assert record["signals"] == ["other"]
    assert text not in run.trace_path.read_text()


@pytest.mark.parametrize("label", LISTED)
def test_each_listed_label_passes_through_unchanged(runtime, label):
    decision, recs, run = route(runtime, [route_reply(signals=[label])])
    record = the_route_record(recs)
    assert record["signals"] == [label]
    assert "signals_masked" not in record
    assert controls(recs, "signal_label_replaced") == []


def test_listed_and_unlisted_labels_keep_their_order(runtime):
    reply = route_reply(signals=["mentions_leave", "dates 23 to 30 December", "ambiguous"])
    decision, recs, run = route(runtime, [reply])
    record = the_route_record(recs)
    assert record["signals"] == ["mentions_leave", "other", "ambiguous"]
    assert len(record["signals_masked"]) == 1


def test_a_label_does_not_change_the_route(runtime):
    listed, _, _ = route(runtime, [route_reply(signals=["mentions_leave"])])
    unlisted, _, _ = route(runtime, [route_reply(signals=["anything at all"])])
    assert (listed.kind, listed.route) == (unlisted.kind, unlisted.route)


def test_a_rerun_trace_holds_no_free_text_label(tmp_path):
    """The stub rows script the free-text label 'scripted stub reply'. A rerun of a row
    through the real loop must keep that text out of every trace file."""
    row = copy.deepcopy(ROWS["S-INFO-01"])
    row["id"] = "S-INFO-01-labels"
    workspace = tmp_path / "ws"
    workspace.mkdir()
    result = run_row(row, REPO, workspace=workspace)
    assert result.status == "pass", result.problems
    traces = [p for p in (workspace / "traces").rglob("*") if p.is_file()]
    assert traces
    text = "\n".join(p.read_text() for p in traces)
    assert "scripted stub reply" not in text
    allowed = set(LISTED)
    routes = [
        json.loads(line)
        for p in traces
        if p.suffix == ".jsonl"
        for line in p.read_text().splitlines()
        if '"control":"route"' in line
    ]
    assert routes
    for record in routes:
        assert set(record.get("signals") or []) <= allowed


# --- start-up and the prompt ---


def test_the_rules_list_must_match_the_code(tmp_path):
    data = yaml.safe_load(SHIPPED.read_text())
    data["routes"]["signal_labels"].append("free_text_label")
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    with pytest.raises(RulesError) as caught:
        load_rules(path)
    assert any("routes.signal_labels" in p for p in caught.value.problems)


def test_the_fallback_must_be_on_the_list(tmp_path):
    data = yaml.safe_load(SHIPPED.read_text())
    data["routes"]["signal_label_fallback"] = "ambiguous_or_other"
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    with pytest.raises(RulesError):
        load_rules(path)


def test_the_code_list_and_the_rules_list_agree():
    assert tuple(contract.SIGNAL_LABELS) == LISTED


def test_the_router_prompt_names_every_label_and_its_examples_use_only_listed_ones():
    for label in LISTED:
        assert label in ROUTE_SYSTEM
    for *_, reply in ROUTE_EXAMPLES:
        assert set(reply["signals"]) <= set(LISTED)
