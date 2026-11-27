"""The router outcomes in the rules file: each typed outcome has one fixed reply.

`routes.router_outcomes` names, for `unclear`, `needs_input` and `unsupported`, the request
outcome, the template, the phrase and the rule ID. Start-up refuses a file where they do
not agree with the rest of the routes section or with the templates.
"""

from pathlib import Path

import pytest
import yaml

from hr_steward.policy.rules import RulesError, load_rules

SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"


def problems_after(tmp_path: Path, change) -> list[str]:
    data = yaml.safe_load(SHIPPED.read_text())
    change(data)
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    with pytest.raises(RulesError) as caught:
        load_rules(path)
    return caught.value.problems


def outcomes(d):
    return d["routes"]["router_outcomes"]


def test_the_shipped_file_names_a_fixed_reply_for_each_router_outcome():
    data = load_rules(SHIPPED).data.routes.router_outcomes
    assert (data.unclear.outcome, data.unclear.template, data.unclear.phrase) == (
        "needs_info",
        "TPL-07",
        "request_details",
    )
    assert (data.needs_input.template, data.needs_input.phrase, data.needs_input.rule_id) == (
        "TPL-07",
        "one_request_per_email",
        "ROUTE-03",
    )
    assert (data.unsupported.outcome, data.unsupported.template, data.unsupported.phrase) == (
        "declined",
        "TPL-12",
        "not_supported",
    )


def test_the_threshold_is_read_from_the_file():
    assert load_rules(SHIPPED).data.routes.confidence_threshold == 0.80


def test_a_router_outcome_is_required(tmp_path):
    problems = problems_after(tmp_path, lambda d: outcomes(d).pop("unsupported"))
    assert any("router_outcomes.unsupported" in p for p in problems)


def test_an_unknown_router_outcome_is_refused(tmp_path):
    def change(d):
        outcomes(d)["maybe"] = dict(outcomes(d)["unclear"])

    assert any("router_outcomes.maybe" in p for p in problems_after(tmp_path, change))


def test_the_phrase_must_be_one_the_template_has(tmp_path):
    def change(d):
        outcomes(d)["unclear"]["phrase"] = "no_such_phrase"

    problems = problems_after(tmp_path, change)
    assert any("router_outcomes.unclear" in p and "phrase" in p for p in problems)


def test_the_template_must_exist(tmp_path):
    def change(d):
        outcomes(d)["unsupported"]["template"] = "TPL-99"

    assert any("router_outcomes.unsupported" in p for p in problems_after(tmp_path, change))


def test_the_rule_must_be_in_the_index(tmp_path):
    def change(d):
        outcomes(d)["unclear"]["rule_id"] = "ROUTE-99"

    assert any("router_outcomes.unclear" in p for p in problems_after(tmp_path, change))


def test_unclear_must_agree_with_the_low_confidence_outcome(tmp_path):
    def change(d):
        d["routes"]["low_confidence_outcome"] = "escalated"

    problems = problems_after(tmp_path, change)
    assert any("router_outcomes.unclear" in p and "low_confidence_outcome" in p for p in problems)


def test_needs_input_must_agree_with_the_multi_intent_outcome(tmp_path):
    def change(d):
        outcomes(d)["needs_input"]["outcome"] = "declined"
        outcomes(d)["needs_input"]["template"] = "TPL-12"
        outcomes(d)["needs_input"]["phrase"] = "declined"

    problems = problems_after(tmp_path, change)
    assert any("router_outcomes.needs_input" in p for p in problems)


def test_a_needs_info_outcome_must_use_the_needs_info_template(tmp_path):
    def change(d):
        outcomes(d)["unclear"]["template"] = "TPL-12"
        outcomes(d)["unclear"]["phrase"] = "not_read"

    problems = problems_after(tmp_path, change)
    assert any("router_outcomes.unclear" in p and "TPL-07" in p for p in problems)
