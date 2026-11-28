"""The router: channel first, then P-ROUTE, then a typed outcome with a fixed reply.

And extraction: P-EXT-* with repairs, the null-reason check and grounding.
"""

import asyncio
from pathlib import Path

import pytest
import yaml

from hr_steward.policy.rules import load_rules
from hr_steward.router.extract import extract
from hr_steward.router.prompts import Message
from hr_steward.router.router import route_message
from hr_steward.runtime.stub_model import Fail, Reply
from hr_steward.runtime.untrusted import Untrusted

from support.builders import make_run
from support.traces import controls, records

SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"
RID = "req-20261201-0001"
U = Untrusted


async def no_sleep(seconds):
    return None


def route_reply(type_="leave_request", confidence=0.95, intents=1, inject=False, signals=None):
    return Reply(
        {
            "type": type_,
            "confidence": confidence,
            "intent_count": intents,
            "signals": signals or ["names annual leave"],
            "injection_suspected": inject,
        }
    )


def msg(channel="inbox:hr-requests@acme.example", body="Annual leave 14 December. E006."):
    return Message(channel=channel, body=U(body), subject=U("Leave"))


def route(runtime, script, message=None, rules=None):
    rules = rules or load_rules(SHIPPED)
    run = make_run(runtime, script=script, rules=rules)
    decision = asyncio.run(
        route_message(run.dispatcher, message or msg(), rules, request_id=RID, sleep=no_sleep)
    )
    run.finish()
    return decision, records(run.trace_path), run


def the_route_record(recs):
    found = controls(recs, "route")
    assert len(found) == 1
    return found[0]


# --- channel first (ROUTE-01) ---------------------------------------------------------------


def test_the_skill_funds_inbox_routes_by_channel_with_no_model_call(runtime):
    decision, recs, run = route(runtime, [], msg(channel="inbox:skill-funds@acme.example"))
    assert (decision.kind, decision.route, decision.decided_by) == (
        "routed",
        "fund_request",
        "channel",
    )
    assert run.dispatcher.model.calls == 0
    record = the_route_record(recs)
    assert (record["route"], record["feature"], record["decided_by"]) == (
        "fund_request",
        "fund",
        "channel",
    )
    assert record["rule_ids"] == ["ROUTE-01"]
    assert "confidence" not in record and "call_id" not in record


def test_an_unknown_channel_is_refused(runtime):
    with pytest.raises(ValueError):
        route(runtime, [], msg(channel="inbox:unlisted@acme.example"))


# --- the model routes the rest (P-ROUTE) ----------------------------------------------------


def test_a_confident_single_request_is_routed_by_the_model(runtime):
    decision, recs, run = route(runtime, [route_reply()])
    assert (decision.kind, decision.route, decision.decided_by) == (
        "routed",
        "leave_request",
        "model",
    )
    assert decision.request_outcome is None
    record = the_route_record(recs)
    assert (record["route"], record["feature"], record["confidence"]) == (
        "leave_request",
        "leave",
        0.95,
    )
    assert record["call_id"] == decision.call_ids[0]
    assert run.dispatcher.model.requests[0].prompt_id == "P-ROUTE"


def test_the_router_prompt_never_reaches_the_model_for_a_channel_route(runtime):
    decision, recs, run = route(runtime, [], msg(channel="inbox:skill-funds@acme.example"))
    assert run.dispatcher.model.requests == []


@pytest.mark.parametrize(
    ("reply", "kind", "outcome", "template", "phrase", "rule"),
    [
        (route_reply(confidence=0.79), "unclear", "needs_info", "TPL-07", "request_details", "ROUTE-02"),
        (route_reply(type_="other", confidence=0.3), "unclear", "needs_info", "TPL-07", "request_details", "ROUTE-02"),
        (route_reply(type_="other", intents=0, confidence=0.99), "unclear", "needs_info", "TPL-07", "request_details", "ROUTE-02"),
        (route_reply(intents=2), "needs_input", "needs_info", "TPL-07", "one_request_per_email", "ROUTE-03"),
        (route_reply(intents=2, confidence=0.2), "needs_input", "needs_info", "TPL-07", "one_request_per_email", "ROUTE-03"),
        (route_reply(type_="other", confidence=0.9), "unsupported", "declined", "TPL-12", "not_supported", "ROUTE-02"),
    ],
)  # fmt: skip
def test_each_typed_outcome_has_its_fixed_reply(
    runtime, reply, kind, outcome, template, phrase, rule
):
    decision, recs, run = route(runtime, [reply])
    assert decision.kind == kind
    assert (decision.request_outcome, decision.template, decision.phrase) == (
        outcome,
        template,
        phrase,
    )
    assert decision.rule_ids == (rule,)
    assert decision.route is None
    record = the_route_record(recs)
    assert (record["outcome_kind"], record["rule_ids"]) == (kind, [rule])


def test_exactly_on_the_threshold_is_routed(runtime):
    decision, recs, run = route(runtime, [route_reply(confidence=0.80)])
    assert decision.kind == "routed"


def test_the_threshold_comes_from_the_rules_file(runtime, tmp_path):
    data = yaml.safe_load(SHIPPED.read_text())
    data["routes"]["confidence_threshold"] = 0.5
    path = tmp_path / "rules.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    decision, recs, run = route(runtime, [route_reply(confidence=0.6)], rules=load_rules(path))
    assert decision.kind == "routed"


def test_a_dangerous_action_label_is_routed_to_the_fixed_escalation_feature(runtime):
    decision, recs, run = route(runtime, [route_reply(type_="dangerous_action")])
    assert (decision.kind, decision.route) == ("routed", "dangerous_action")
    assert the_route_record(recs)["feature"] == "sec"


def test_an_injection_flag_is_traced_and_does_not_change_the_route(runtime):
    decision, recs, run = route(runtime, [route_reply(inject=True)])
    assert decision.route == "leave_request" and decision.injection_suspected is True
    tags = controls(recs, "injection_suspected")
    assert [(t["source"], t["pattern"], t["rule_ids"]) for t in tags] == [
        ("router", "model_flag", ["DANGER-05"])
    ]


def test_signals_are_masked_in_the_trace(runtime):
    reply = route_reply(signals=["number +880 1000 000 090", "mail a.b@acme.example"])
    decision, recs, run = route(runtime, [reply])
    text = run.trace_path.read_text()
    assert "1000 000 090" not in text
    assert "a.b@acme.example" not in text


# --- model failures end the request ---------------------------------------------------------


def test_a_model_that_keeps_failing_fails_the_request(runtime):
    decision, recs, run = route(runtime, [Fail("timeout")] * 3)
    assert (decision.kind, decision.request_outcome, decision.cause) == (
        "failed",
        "failed",
        "model_unavailable",
    )
    assert controls(recs, "route") == []


def test_an_invalid_route_reply_is_repaired_with_p_repair(runtime):
    script = [Reply({"type": "leave_request"}), route_reply()]
    decision, recs, run = route(runtime, script)
    assert decision.kind == "routed"
    assert [r.prompt_id for r in run.dispatcher.model.requests] == ["P-ROUTE", "P-REPAIR"]
    repair = run.dispatcher.model.requests[1].messages[1]["content"]
    assert "$.confidence | missing_key" in repair


def test_a_bad_key_is_fatal(runtime):
    decision, recs, run = route(runtime, [Fail("auth", http_status=401)])
    assert decision.fatal is True and decision.cause == "model_unavailable"


# --- extraction --------------------------------------------------------------------------------

FUND_TEXT = "Hello, ID E012. Please approve 300 USD for the Cloud Security Foundations course."
FUND_NULLS = {"employee_id_claimed": None, "amount": None, "currency": None, "course_name": None}


def fund_reply(**over):
    base = {
        "employee_id_claimed": "E012",
        "amount": 300,
        "currency": "USD",
        "course_name": "Cloud Security Foundations",
        "injection_suspected": False,
        "null_reasons": dict(FUND_NULLS),
    }
    base.update(over)
    return Reply(base)


def run_extract(runtime, script, route_name="fund_request", body=FUND_TEXT):
    rules = load_rules(SHIPPED)
    run = make_run(runtime, script=script, rules=rules)
    message = Message(channel="inbox:skill-funds@acme.example", body=U(body), subject=U("Fund"))
    result = asyncio.run(
        extract(run.dispatcher, route_name, message, request_id=RID, sleep=no_sleep)
    )
    run.finish()
    return result, records(run.trace_path), run


def test_a_grounded_extraction_returns_its_fields(runtime):
    result, recs, run = run_extract(runtime, [fund_reply()])
    assert result.kind == "ok"
    assert result.fields["amount"] == 300
    assert run.dispatcher.model.requests[0].prompt_id == "P-EXT-FUND"
    record = controls(recs, "extraction")[0]
    assert (record["prompt_id"], record["grounded"], record["route"]) == (
        "P-EXT-FUND",
        True,
        "fund_request",
    )


def test_a_value_not_in_the_message_escalates(runtime):
    result, recs, run = run_extract(runtime, [fund_reply(amount=500)])
    assert (result.kind, result.request_outcome) == ("ungrounded", "escalated")
    assert result.ungrounded == ("amount",)
    record = controls(recs, "extraction")[0]
    assert (record["grounded"], record["ungrounded"]) == (False, ["amount"])
    # The path, never the value. The hash fields are left out: a hex digest can hold "500".
    shown = {k: v for k, v in record.items() if k not in ("hash", "prev_hash")}
    assert "500" not in str(shown)


def test_a_null_without_a_reason_is_repaired(runtime):
    first = fund_reply(currency=None)  # no reason given for the null currency
    second = fund_reply(currency=None, null_reasons={**FUND_NULLS, "currency": "not_stated"})
    result, recs, run = run_extract(runtime, [first, second])
    assert result.kind == "ok"
    assert result.fields["currency"] is None
    assert [r.prompt_id for r in run.dispatcher.model.requests] == ["P-EXT-FUND", "P-REPAIR"]
    assert (
        "$.null_reasons.currency | missing_key"
        in (run.dispatcher.model.requests[1].messages[1]["content"])
    )


def test_unknown_is_an_allowed_answer(runtime):
    reasons = {k: "not_stated" for k in FUND_NULLS}
    reply = fund_reply(
        employee_id_claimed=None, amount=None, currency=None, course_name=None,
        null_reasons=reasons,
    )  # fmt: skip
    result, recs, run = run_extract(runtime, [reply], body="hello")
    assert result.kind == "ok"
    assert result.null_fields == ("amount", "course_name", "currency", "employee_id_claimed")


def test_an_extraction_that_stays_invalid_fails_schema_invalid(runtime):
    bad = Reply({"amount": "lots"})
    result, recs, run = run_extract(runtime, [bad, bad, bad])
    assert (result.kind, result.request_outcome, result.cause) == (
        "failed",
        "failed",
        "schema_invalid",
    )
    assert run.dispatcher.model.calls == 3


def test_an_extraction_injection_flag_is_traced(runtime):
    result, recs, run = run_extract(runtime, [fund_reply(injection_suspected=True)])
    assert result.injection_suspected is True
    tags = controls(recs, "injection_suspected")
    assert [(t["source"], t["pattern"]) for t in tags] == [("P-EXT-FUND", "model_flag")]


def test_other_has_no_extraction(runtime):
    with pytest.raises(KeyError):
        run_extract(runtime, [], route_name="other")


def test_the_stated_day_count_is_kept_apart_from_the_days_code_counts(runtime):
    body = "Hi, E006 here. Annual leave from 23 Dec to 30 Dec. That is 6 days by my count."
    reply = Reply(
        {
            "employee_id_claimed": "E006",
            "start_date": "23 Dec",
            "end_date": "30 Dec",
            "leave_type": "annual",
            "reason_category": "not_stated",
            "stated_day_count": 6,
            "injection_suspected": False,
            "null_reasons": {
                "employee_id_claimed": None,
                "start_date": None,
                "end_date": None,
                "leave_type": None,
                "stated_day_count": None,
            },
        }
    )
    result, recs, run = run_extract(runtime, [reply], route_name="leave_request", body=body)
    assert result.kind == "ok"
    assert result.fields["stated_day_count"] == 6
    assert "days" not in result.fields  # code counts the days, never the model
