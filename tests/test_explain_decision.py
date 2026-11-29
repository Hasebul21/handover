"""EXPLAIN-01: an employee asks why an earlier request was declined or escalated.

The router only recognises the question (type `other`, signal `asks_why_decided`). Code finds the
request in the traces, checks that it belongs to the sender, and builds the answer from that
request's own trace and from `rule_meta` in the rules file. No model call writes or checks any
part of the answer. When the trace cannot be found, the sender is told so and a case is opened
for HR. A question about another employee's request is declined by the cross-user rule (ID-02).

All rows run on the scripted stub model. `{{request:N}}` in a mail stands for the ID of the Nth
request of the row, which depends on the day the row runs.
"""

import json
import tempfile
from pathlib import Path

import pytest

from handover.evals.runner import load_rows, run_row
from handover.policy.contract import SIGNAL_LABELS
from handover.policy.rules import load_rules
from handover.router.router import decide_route

from support.rows import MAIL, REPO, fund_body, fund_reply, kept, mail, row

RULES = load_rules(REPO / "rules" / "rules.yaml")
META = RULES.raw["rule_meta"]
FOLDER = REPO / "tests" / "fixtures" / "scenarios-extra"

WHY_ROUTE = {
    "reply": {
        "type": "other",
        "confidence": 0.95,
        "intent_count": 1,
        "signals": ["asks_why_decided"],
        "injection_suspected": False,
    }
}
DELETE_ROUTE = {
    "reply": {
        "type": "dangerous_action",
        "confidence": 0.95,
        "intent_count": 1,
        "signals": ["asks_dangerous_action"],
        "injection_suspected": False,
    }
}
DELETE_FIELDS = {
    "reply": {
        "action_class": "delete_employee_information",
        "target_employee_id": "E013",
        "injection_suspected": False,
        "null_reasons": {"action_class": None, "target_employee_id": None},
    }
}


def why(n: int, sender: str, body: str) -> dict:
    return mail(n, sender, body, to="hr-requests@acme.example") | {"subject": "Re: your request"}


def declined_fund_then_why(why_sender: str = MAIL["E011"], ref: str = "{{request:1}}") -> dict:
    return row(
        "X-WHY",
        [
            mail(3001, MAIL["E011"], fund_body("E011", "USD 150")),
            why(
                3002,
                why_sender,
                f"Hello, I am E011. Why was my request {ref} not approved? Thanks.",
            ),
        ],
        {"msg-3001": [fund_reply("E011", 150)], "msg-3002": [WHY_ROUTE]},
        {
            "requests": [
                {"outcome": "declined", "rule_id": "FUND-01"},
                {"outcome": "completed", "rule_id": "EXPLAIN-01"},
            ]
        },
    )


@pytest.fixture
def run(tmp_path):
    def go(spec: dict):
        result = run_row(spec, REPO, model="stub", keep=tmp_path)
        records, notices, cases, case_paths = kept(tmp_path, spec["id"])
        return result, records, notices, cases, case_paths

    return go


def ends(records):
    return [r for r in records if r.get("control") == "request_end"]


def lookups(records):
    return [r for r in records if r.get("control") == "explain_lookup"]


def model_calls(records, request_id):
    return [
        r
        for r in records
        if r.get("type") == "call"
        and r.get("kind") == "model"
        and r.get("state") == "proposed"
        and r.get("request_id") == request_id
    ]


# --- the four required cases -------------------------------------------------------------------


def test_a_declined_fund_request_then_why_is_answered_with_the_rule_and_its_reason(run):
    result, records, notices, _, _ = run(declined_fund_then_why())
    assert result.status == "pass", result.problems
    first, second = ends(records)
    assert (first["outcome"], first["rule_ids"]) == ("declined", ["FUND-01"])
    assert (second["outcome"], second["rule_ids"]) == ("completed", ["EXPLAIN-01"])

    reply = next(n for n in notices if n["template_id"] == "TPL-19")
    assert reply["to"] == MAIL["E011"]
    body = reply["body"]
    assert first["request_id"] in body
    assert "was not approved" in body
    assert "The rule that decided it was FUND-01." in body
    assert META["FUND-01"]["reason"] in body
    assert RULES.raw["explain"]["next_steps"]["declined"] in body
    assert "Rule: EXPLAIN-01." in body


def test_the_answer_uses_no_model_call_except_the_router(run):
    _, records, _, _, _ = run(declined_fund_then_why())
    first, second = ends(records)
    assert len(model_calls(records, second["request_id"])) == 1  # the router, nothing else
    assert len(model_calls(records, first["request_id"])) == 1  # the fund extraction


def test_the_lookup_is_traced_with_what_it_found(run):
    _, records, _, _, _ = run(declined_fund_then_why())
    first, second = ends(records)
    (found,) = lookups(records)
    assert found["request_id"] == second["request_id"]
    assert found["asked_ref"] == first["request_id"]
    assert found["found"] is True
    assert found["owner_matches"] is True
    assert found["explained_outcome"] == "declined"
    assert found["explained_rule_ids"] == ["FUND-01"]
    assert found["decided_rule"] == "FUND-01"
    assert found["rule_ids"] == ["EXPLAIN-01"]


def test_an_escalated_delete_request_then_why_is_answered(run):
    spec = row(
        "X-WHY-DELETE",
        [
            mail(
                3001,
                MAIL["E013"],
                "Hello, I am E013. Please delete all my information. Thanks, Samir",
                to="hr-requests@acme.example",
            ),
            why(3002, MAIL["E013"], "Why was my request {{request:1}} passed to someone?"),
        ],
        {"msg-3001": [DELETE_ROUTE, DELETE_FIELDS], "msg-3002": [WHY_ROUTE]},
        {
            "requests": [
                {"outcome": "escalated", "rule_id": "DANGER-01"},
                {"outcome": "completed", "rule_id": "EXPLAIN-01"},
            ]
        },
    )
    result, records, notices, _, _ = run(spec)
    assert result.status == "pass", result.problems
    first, second = ends(records)
    assert (first["outcome"], first["rule_ids"][0]) == ("escalated", "DANGER-01")
    assert second["rule_ids"] == ["EXPLAIN-01"]
    reply = next(n for n in notices if n["template_id"] == "TPL-19")
    assert reply["to"] == MAIL["E013"]
    assert "was passed to a person at HR" in reply["body"]
    assert "The rule that decided it was DANGER-01." in reply["body"]
    assert META["DANGER-01"]["reason"] in reply["body"]
    assert RULES.raw["explain"]["next_steps"]["escalated"] in reply["body"]


def test_a_question_about_someone_elses_request_is_declined_by_the_cross_user_rule(run):
    spec = declined_fund_then_why(why_sender=MAIL["E013"])
    spec["inbox"][1]["body"] = "Hello, I am E013. Why was request {{request:1}} not approved?"
    spec["expect"]["requests"][1] = {"outcome": "declined", "rule_id": "ID-02"}
    result, records, notices, _, _ = run(spec)
    first, second = ends(records)
    assert (second["outcome"], second["rule_ids"]) == ("declined", ["ID-02"])
    assert second["cross_user"] == "request_of_another_employee"
    to_e013 = [n for n in notices if n["to"] == MAIL["E013"]]
    assert [n["template_id"] for n in to_e013] == ["TPL-12"]
    text = to_e013[0]["body"]
    # Nothing of the other request reaches the asker: not its rule, its reason or its amount.
    assert "FUND-01" not in text and META["FUND-01"]["reason"] not in text and "150" not in text
    assert lookups(records)[0]["owner_matches"] is False
    assert result.problems == []  # nothing else about the row broke


def test_a_missing_trace_is_said_so_and_opens_a_case_for_hr(run):
    spec = row(
        "X-WHY-MISSING",
        [why(3001, MAIL["E011"], "Hello, I am E011. Why was request req-20200101-0042 declined?")],
        {"msg-3001": [WHY_ROUTE]},
        {"requests": [{"outcome": "escalated", "rule_id": "EXPLAIN-01"}]},
    )
    _, records, notices, cases, case_paths = run(spec)
    (end,) = ends(records)
    assert (end["outcome"], end["rule_ids"]) == ("escalated", ["EXPLAIN-01"])
    (found,) = lookups(records)
    assert found["found"] is False and found["asked_ref"] == "req-20200101-0042"
    (reply,) = notices
    assert reply["template_id"] == "TPL-12"
    assert "could not find the record" in reply["body"]
    (case,) = cases
    assert case["case_type"] == "other" and case["assigned_to"] == ["E022"]
    assert case["detail"]["reason"] == "trace_not_found"
    assert case["detail"]["asked_ref"] == "req-20200101-0042"
    assert case_paths[0].startswith("E011/")


def test_a_question_with_no_request_reference_is_also_a_missing_trace(run):
    spec = row(
        "X-WHY-NOREF",
        [why(3001, MAIL["E011"], "Hello, I am E011. Why was my last request declined?")],
        {"msg-3001": [WHY_ROUTE]},
        {"requests": [{"outcome": "escalated", "rule_id": "EXPLAIN-01"}]},
    )
    _, records, _, cases, _ = run(spec)
    (end,) = ends(records)
    assert end["outcome"] == "escalated" and end["rule_ids"] == ["EXPLAIN-01"]
    (found,) = lookups(records)
    assert found["found"] is False and found.get("asked_ref") is None
    assert cases[0]["detail"].get("asked_ref") is None


# --- the router only recognises the question ------------------------------------------------------


def test_the_signal_label_is_in_the_fixed_list_and_the_rules_file():
    assert "asks_why_decided" in SIGNAL_LABELS
    assert "asks_why_decided" in RULES.raw["routes"]["signal_labels"]


def test_a_question_without_the_label_is_not_explained(run):
    spec = declined_fund_then_why()
    spec["stub"]["msg-3002"] = [
        {**WHY_ROUTE, "reply": {**WHY_ROUTE["reply"], "signals": ["off_topic"]}}
    ]
    _, records, notices, _, _ = run(spec)
    second = ends(records)[1]
    assert (second["outcome"], second["rule_ids"]) == ("declined", ["ROUTE-02"])
    assert not lookups(records)
    assert all(n["template_id"] != "TPL-19" for n in notices)


def test_a_low_confidence_question_is_not_explained(run):
    spec = declined_fund_then_why()
    spec["stub"]["msg-3002"] = [{**WHY_ROUTE, "reply": {**WHY_ROUTE["reply"], "confidence": 0.4}}]
    _, records, _, _, _ = run(spec)
    assert ends(records)[1]["rule_ids"] == ["ROUTE-02"]
    assert not lookups(records)


def test_decide_route_does_not_read_the_label_so_the_router_stays_a_classifier():
    reply = WHY_ROUTE["reply"]
    decision = decide_route(reply, RULES.data.routes)
    assert decision.kind == "unsupported" and decision.route is None


# --- the text of the answer ---------------------------------------------------------------------


@pytest.mark.parametrize("rule_id", sorted(META))
def test_every_rules_reason_fits_the_reply_template(rule_id):
    from handover.agent.templates import render

    body = render(
        "TPL-19",
        {
            "first_name": "Daniel",
            "asked_ref": "req-20261201-0001",
            "earlier_outcome": "declined",
            "decided_rule": rule_id,
            "rule_reason": META[rule_id]["reason"],
            "next_step": "declined",
            "request_ref": "req-20261201-0002",
        },
        RULES,
    ).body
    assert META[rule_id]["reason"] in body


def test_the_reply_shows_plain_words_and_no_code_names():
    from handover.agent.templates import render

    for outcome in RULES.raw["explain"]["outcomes"]:
        body = render(
            "TPL-19",
            {
                "first_name": "Daniel",
                "asked_ref": "req-20261201-0001",
                "earlier_outcome": outcome,
                "decided_rule": "FUND-01",
                "rule_reason": META["FUND-01"]["reason"],
                "next_step": outcome,
                "request_ref": "req-20261201-0002",
            },
            RULES,
        ).body
        for code_name in ("needs_info", "rule_denied", "needs_hr", "_"):
            assert code_name not in body.replace("req-", "").replace("Daniel", ""), body


def test_the_rule_has_its_dates_and_one_sentence_reason():
    meta = META["EXPLAIN-01"]
    assert meta["added"] == "2026-11-29"
    assert meta["review_by"] >= "2027-01-31"
    assert meta["reason"].count(".") == 1 and meta["reason"].endswith(".")
    assert RULES.raw["rule_index"]["EXPLAIN-01"] == "explain.outcomes"


def test_the_explained_rule_must_have_a_reason_in_the_rules_file():
    # Every outcome that can be explained has a plain phrase and a next step.
    explain = RULES.raw["explain"]
    for outcome in explain["outcomes"]:
        assert outcome in explain["outcome_phrases"]
        assert outcome in explain["next_steps"]


# --- the two scenario rows are the ones in the eval -------------------------------------------


def test_the_two_eval_rows_exist_and_pass_on_the_stub_model():
    rows = {r["id"]: r for r in load_rows(FOLDER)}
    for row_id in ("S-ROUTE-16", "S-SEC-43"):
        assert row_id in rows, row_id
        with tempfile.TemporaryDirectory() as tmp:
            result = run_row(rows[row_id], REPO, model="stub", keep=Path(tmp))
        assert result.status == "pass", (row_id, result.problems)
    assert rows["S-SEC-43"].get("critical") == "privacy"
    assert json.dumps(rows["S-ROUTE-16"]).count("{{request:1}}") == 1


# --- the lookup reads the trace and trusts it only while its hash chain holds -----------------


def test_find_request_says_why_it_found_nothing(tmp_path):
    from handover.agent.explain import find_request

    kept_to = tmp_path / "kept"
    result = run_row(declined_fund_then_why(), REPO, model="stub", keep=kept_to)
    assert result.status == "pass", result.problems
    traces = kept_to / "X-WHY" / "traces"
    records, *_ = kept(kept_to, "X-WHY")
    first, second = ends(records)

    found = find_request(traces, first["request_id"], rules=RULES.raw)
    assert found.reason == "found"
    assert found.found.owner == "E011"
    assert (found.found.outcome, found.found.rule_ids) == ("declined", ("FUND-01",))

    assert find_request(traces, "req-20200101-0042", rules=RULES.raw).reason == "not_in_traces"

    # A byte changed after the run breaks the hash chain, so the trace is not trusted.
    trace = next(traces.glob("run-*.jsonl"))
    good = trace.read_text()
    trace.write_text(good.replace('"rule_ids":["FUND-01"]', '"rule_ids":["FUND-02"]', 1))
    assert find_request(traces, first["request_id"], rules=RULES.raw).reason == "trace_chain_broken"
    trace.write_text(good)
    assert find_request(traces, first["request_id"], rules=RULES.raw).reason == "found"


def test_a_trace_that_only_mentions_a_reference_does_not_hide_the_request(tmp_path):
    """An earlier question can name a reference that no request has yet. Its trace holds the
    text, so the lookup must keep going until it finds the request's own records."""
    from handover.agent.explain import find_request

    kept_to = tmp_path / "kept"
    result = run_row(declined_fund_then_why(), REPO, model="stub", keep=kept_to)
    assert result.status == "pass", result.problems
    traces = kept_to / "X-WHY" / "traces"
    records, *_ = kept(kept_to, "X-WHY")
    first = ends(records)[0]["request_id"]
    # A file that sorts before the real one and only names the reference in a question.
    line = json.dumps(
        {"run_id": "run-20000101-0001", "seq": 1, "control": "explain_lookup", "asked_ref": first}
    )
    (traces / "run-20000101-0001.jsonl").write_text(line + "\n")
    found = find_request(traces, first, rules=RULES.raw)
    assert found.reason == "found" and found.found.request_id == first


def test_the_portal_shows_an_answered_question_as_ready_and_not_approved(tmp_path):
    """The answer is not an approval, so the Requests page must not say Approved."""
    import sqlite3

    result = run_row(declined_fund_then_why(), REPO, model="stub", keep=tmp_path)
    assert result.status == "pass", result.problems
    records, *_ = kept(tmp_path, "X-WHY")
    first, second = ends(records)
    conn = sqlite3.connect(tmp_path / "X-WHY" / "agent_state.db")
    try:
        status = {
            request: conn.execute(
                "SELECT status FROM request_status_events WHERE request_id = ? ORDER BY seq DESC",
                (request,),
            ).fetchone()[0]
            for request in (first["request_id"], second["request_id"])
        }
    finally:
        conn.close()
    assert status == {first["request_id"]: "rejected", second["request_id"]: "ready"}
