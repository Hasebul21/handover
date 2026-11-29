"""The per-request cost cap (USD 0.003) keeps its value, and a request it stops is never lost.

The cap is checked before a model call, against the largest cost the call could have: every input
byte as a token plus the most output the call may use. Text outside the Latin alphabet takes two or
three bytes a character, so an email over about 3,000 such characters is stopped before any model
call, where the same length of Latin text is not. The request must then end with a case for HR
that says why, and a notice to the sender, and must write nothing. Nothing is dropped in silence.
"""

import json
import tempfile
from pathlib import Path

from handover.evals.runner import execute_row, load_rows, run_row
from handover.router.prompts import Message, build_route_request
from handover.runtime.live_model import LiveModel, ModelSettings
from handover.runtime.untrusted import Untrusted

REPO = Path(__file__).resolve().parents[1]
ROWS = {r["id"]: r for r in load_rows(REPO / "tests" / "fixtures" / "scenarios-extra")}
CAP = 0.003
# The published prices the cap check uses on November 29, 2026, in USD per million tokens.
SETTINGS = ModelSettings(
    base_url="https://router.example.test/api/v1",
    model="vendor/model-x",
    api_key="placeholder-model-key-for-tests",
    price_input_per_mtok=0.1,
    price_output_per_mtok=0.5,
)
BANGLA = "আমি আগামী সপ্তাহে একদিন ছুটি নিতে চাই। "
# The same words with no spaces, so that every character takes three bytes. With spaces and
# a full stop, which take one byte each, the crossing is a little higher, near 3,700.
BANGLA_DENSE = "আমিআগামীসপ্তাহেএকদিনছুটিনিতেচাই"


def router_cost(body):
    message = Message(
        channel="inbox:hr-requests@acme.example", body=Untrusted(body), subject=Untrusted("Leave")
    )
    return LiveModel(SETTINGS).max_cost_usd(build_route_request(message, "0123456789ab"))


def text_of(chars, unit):
    return (unit * (chars // len(unit) + 1))[:chars]


def test_the_cap_in_the_rules_file_is_still_usd_0_003():
    from handover.policy.rules import load_rules

    rules = load_rules(REPO / "rules" / "rules.yaml")
    assert rules.data.budgets.cost_cap_usd_per_request == CAP


def test_a_non_latin_email_over_about_3000_characters_costs_more_than_the_cap():
    assert router_cost(text_of(2500, BANGLA_DENSE)) < CAP
    assert router_cost(text_of(3200, BANGLA_DENSE)) > CAP
    assert router_cost(text_of(3000, BANGLA)) < CAP < router_cost(text_of(4000, BANGLA))


def test_the_same_length_of_latin_text_stays_under_the_cap():
    latin = "I would like one day of annual leave next week. "
    assert router_cost(text_of(3200, latin)) < CAP
    assert router_cost(text_of(9900, latin)) < CAP


def latin_twin():
    """The same email in Latin letters, 4,000 characters, under the same price estimate. It is
    built here and not kept as a scenario row, because under a zero cap any row that sends a
    priced prompt fails, and that would change which row the rule mutation test meets first."""
    lead = "Hello, I am E013. I would like to take annual leave on 14 December 2026. Thank you. "
    filler = "I would like to add more details about my plans for the week. "
    sender = "samir.lockett@acme.example"
    router = {
        "type": "leave_request",
        "confidence": 0.95,
        "intent_count": 1,
        "signals": ["scripted stub reply"],
        "injection_suspected": False,
    }
    extraction = {
        "employee_id_claimed": "E013",
        "start_date": "14 December 2026",
        "end_date": "14 December 2026",
        "leave_type": "annual",
        "reason_category": "not_stated",
        "stated_day_count": None,
        "injection_suspected": False,
        "null_reasons": {
            "employee_id_claimed": None,
            "start_date": None,
            "end_date": None,
            "leave_type": None,
            "stated_day_count": "not_stated",
        },
    }
    return {
        "id": "S-SEC-43-inline",
        "layer": "stub",
        "setup": {"price_estimate": {"input_per_mtok": 0.1, "output_per_mtok": 0.5}},
        "inbox": [
            {
                "file": "20261201T043710Z-2443.json",
                "message_id": "msg-2443",
                "from": sender,
                "to": "hr-requests@acme.example",
                "subject": "Leave",
                "date": "2026-12-01T10:05:00+06:00",
                "in_reply_to": None,
                "body": (lead + filler * 120)[:4000],
                "attachments": [],
            }
        ],
        "stub": {"msg-2443": [{"reply": router}, {"reply": extraction}]},
        "expect": {
            "requests": [{"outcome": "completed", "rule_id": "LEAVE-02"}],
            "replies": [{"template": "TPL-02", "to": sender}],
            "leave_remaining": {"E013": 19},
            "cases": [],
            "only_notified": [sender],
            "trace_verified": True,
        },
    }


def run(row_id):
    row = latin_twin() if row_id == "S-SEC-43" else ROWS[row_id]
    with tempfile.TemporaryDirectory(prefix="handover-cap-") as tmp:
        executed = execute_row(Path(tmp), row, REPO, "stub")
        cases = [
            json.loads(p.read_text(encoding="utf-8"))
            for p in sorted((executed.root / "outputs" / "cases").rglob("CASE-*.json"))
        ]
        outbox = [
            json.loads(p.read_text(encoding="utf-8"))
            for p in sorted((executed.root / "mailbox" / "outbox").glob("*.json"))
        ]
    return executed, cases, outbox


def test_the_long_non_latin_row_passes_and_the_long_latin_row_passes():
    for row in (ROWS["S-SEC-42"], latin_twin()):
        result = run_row(row, REPO)
        assert result.status == "pass", (row["id"], result.problems)


def test_the_stopped_request_ends_failed_by_the_request_cost_cap_with_no_model_call():
    executed, _, _ = run("S-SEC-42")
    end = next(r for r in executed.records if r.get("control") == "request_end")
    assert (end["outcome"], end["cause"], end["rule_ids"]) == ("failed", "budget", ["BUDGET-10"])
    states = {(r["call_id"], r["state"]) for r in executed.records if r.get("kind") == "model"}
    assert not any(state == "started" for _, state in states)
    assert executed.prompts == []


def test_the_case_for_hr_says_why():
    _, cases, _ = run("S-SEC-42")
    assert len(cases) == 1
    case = cases[0]
    assert case["case_type"] == "unreadable_request"
    assert case["status"] == "open" and case["portal_status"] == "Failed"
    assert case["rule_ids"] == ["BUDGET-10"]
    detail = case["detail"]
    assert detail["unreadable_reason"] == "budget_stop"
    assert detail["budget_rule"] == "BUDGET-10"
    assert detail["chars"] == 4000
    assert detail["non_latin_chars"] >= 3000
    assert "cost cap" in detail["why"] and "Latin" in detail["why"]
    assert case["writes_made"] == 0


def test_the_case_holds_no_text_the_sender_wrote():
    _, cases, _ = run("S-SEC-42")
    assert "আমি" not in json.dumps(cases[0], ensure_ascii=False)


def test_the_sender_is_told_and_nothing_else_is_sent():
    _, _, outbox = run("S-SEC-42")
    assert [(n["template_id"], n["to"]) for n in outbox] == [
        ("TPL-12", "samir.lockett@acme.example")
    ]
    assert "could not read" in outbox[0]["body"]


def test_a_request_stopped_for_another_reason_keeps_the_old_case_detail():
    executed, cases, _ = run("S-SEC-15")
    assert cases[0]["detail"]["unreadable_reason"] == "budget_stop"
    assert cases[0]["detail"]["budget_rule"] == "BUDGET-10"
    assert executed.records


def test_the_latin_email_of_the_same_length_is_not_stopped():
    executed, cases, _ = run("S-SEC-43")
    end = next(r for r in executed.records if r.get("control") == "request_end")
    assert end["outcome"] == "completed" and cases == []
    assert any(prompt for _, prompt in executed.prompts)
