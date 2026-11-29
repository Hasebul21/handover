"""A reply names a rule ID only if that rule fired in this run, read from the trace.

The names come from the rules the trace records for the request, and never from a constant
in the template. A request that hit rule R names R. A request that did not hit R never
names it. The check runs for every template that can name a rule, then across every
scenario row on the stub model.
"""

import asyncio
import json
import re
from decimal import Decimal
from pathlib import Path

import pytest

from handover.agent.cases import CaseStore
from handover.agent.scope import RequestScope
from handover.agent.templates import render
from handover.evals.runner import load_rows, run_row
from handover.mailbox.outbox import Outbox
from handover.policy.rules import load_rules
from handover.runtime.rule_hits import request_fired_rules
from handover.runtime.trace import read_trace
from handover.tools.files import FileTools

REPO = Path(__file__).resolve().parents[1]
RULES = load_rules(REPO / "rules" / "rules.yaml")
RULE_ID = re.compile(r"Rule: ([A-Z]+-\d{2})\.")
REF = "req-20261201-0001"
CASE = "CASE-20261201-0001"

SAMPLES = {
    "waited_days": 2,
    "request_ref": REF,
    "case_id": CASE,
    "first_name": "Ann",
    "first_request_ref": "req-20261130-0001",
    "first_status": "approved",
    "employee_id": "E011",
    "requester_ref": "E011",
    "leave_type": "annual",
    "start_date": "2026-12-23",
    "end_date": "2026-12-30",
    "window_start": "2026-12-07",
    "window_end": "2026-12-11",
    "days": 5,
    "stated_days": 8,
    "remaining_days": 3,
    "shortfall_days": 2,
    "duration_minutes": 30,
    "amount": Decimal("50"),
    "currency": "USD",
    "remaining_balance": Decimal("50"),
    "balance_before": Decimal("100"),
    "days_before": 5,
    "recipient_role": "hr_y",
    "team": "Data",
    "slot_list": ["s1 Tue 2026-12-08 10:00"],
    "flags": ["none"],
    "blockers": ["none"],
    "attendee_count": 4,
    "event_ref": "EV-1",
    "period_start": "2026-11-01",
    "period_end": "2026-11-30",
    "report_path": "outputs/reports/leave-report-2026-11-run-20261201-0001.md",
    "headcount": 24,
    "leave_days": 10,
    "absence_days": 1,
    "gap_days": 2,
    "review_items": 3,
    "result_phrase": "declined",
    "need": "amount",
    "action_class": "bulk_update",
    "reason_category": "personal",
    "updated_fields": ["name"],
    "held_fields": ["address"],
    "changes": [{"field": "name", "before": "Ann", "after": "Anne"}],
    "kept": [{"field": "address", "value": "1 Road"}],
    "asked_ref": "req-20261201-0002",
    "earlier_outcome": "declined",
    "decided_rule": "FUND-01",
    "rule_reason": "The yearly limit is set by the policy and enforced by code.",
    "next_step": "declined",
}


def _slots(template_id: str, rule_id: str | None = None) -> dict:
    template = RULES.data.templates.items()[template_id]
    slots = {name: SAMPLES[name] for name in template.slots if name != "rule_id"}
    if "rule_id" in template.slots:
        slots["rule_id"] = rule_id
    for name in template.optional_slots or []:
        slots[name] = None
    return slots


def _templates_that_name_a_rule() -> list[str]:
    found = []
    for template_id, template in sorted(RULES.data.templates.items().items()):
        if RULE_ID.search(template.text) or "rule_id" in template.slots:
            found.append(template_id)
    return found


def _named_in_text(template_id: str) -> set[str]:
    return set(RULE_ID.findall(RULES.data.templates.items()[template_id].text))


def _render(template_id: str, fired: set[str], rule_id: str | None = None):
    return render(template_id, _slots(template_id, rule_id), RULES, fired=frozenset(fired))


def test_the_templates_that_can_name_a_rule_are_found():
    names = _templates_that_name_a_rule()
    assert {"TPL-01", "TPL-02", "TPL-04", "TPL-05", "TPL-07", "TPL-12"} <= set(names)


@pytest.mark.parametrize("template_id", _templates_that_name_a_rule())
def test_a_reply_names_a_rule_the_trace_shows(template_id):
    for rule_id in sorted(_named_in_text(template_id)):
        out = _render(template_id, {rule_id}, rule_id=rule_id)
        assert rule_id in RULE_ID.findall(out.body), (template_id, rule_id)
    if "rule_id" in RULES.data.templates.items()[template_id].slots:
        out = _render(template_id, {"FUND-02"}, rule_id="FUND-02")
        assert "FUND-02" in RULE_ID.findall(out.body), template_id


@pytest.mark.parametrize("template_id", _templates_that_name_a_rule())
def test_a_reply_never_names_a_rule_the_trace_does_not_show(template_id):
    out = _render(template_id, set(), rule_id="FUND-02")
    assert RULE_ID.findall(out.body) == [], (template_id, out.body)
    # A rule that fired, but not the one the template would have named, does not stand in.
    other = _render(template_id, {"ROUTE-01"}, rule_id="FUND-02")
    assert "FUND-02" not in other.body
    for rule_id in _named_in_text(template_id):
        assert rule_id not in other.body, (template_id, rule_id)


def test_a_slot_rule_is_named_only_when_the_trace_shows_it():
    named = _render("TPL-12", {"FUND-02"}, rule_id="FUND-02")
    assert "Rule: FUND-02." in named.body
    unnamed = _render("TPL-12", {"FUND-05"}, rule_id="FUND-02")
    assert "FUND-02" not in unnamed.body
    assert "FUND-05" not in unnamed.body
    assert unnamed.body.startswith("Hello Ann. Your request was not approved.")


def test_a_reply_without_a_trace_reader_keeps_the_old_text():
    out = render("TPL-05", _slots("TPL-05"), RULES)
    assert out.body.endswith("Rule: FUND-01.")


# --- the real send path, with a trace reader ---


def _tools(tmp_path, fired, fire=None):
    outbox = Outbox(tmp_path / "outbox", ["acme.example", "mail.example"])
    tools = FileTools(
        outbox=outbox,
        cases=CaseStore(tmp_path / "cases"),
        rules=RULES,
        scope=RequestScope(),
        run_id=lambda: "run-20261201-0001",
        fired_rules=fired,
        fire_rule=fire,
    )
    return tools, outbox


def _send(tools, template, slots):
    args = {
        "address": "ann@acme.example",
        "template": template,
        "slots": slots,
        "kind": "reply",
        "purpose": "reply",
        "request_id": REF,
        "in_reply_to": None,
    }
    result = asyncio.run(tools.send_message(args))
    return result


def _body(tmp_path, result) -> str:
    return json.loads((tmp_path / "outbox" / result.data["path"]).read_text())["body"]


def test_the_send_tool_names_the_rule_the_trace_holds(tmp_path):
    tools, _ = _tools(tmp_path, lambda request_id: {"FUND-02"})
    result = _send(tools, "TPL-12", _slots("TPL-12", "FUND-02"))
    assert "Rule: FUND-02." in _body(tmp_path, result)


def test_the_send_tool_drops_a_rule_the_trace_does_not_hold(tmp_path):
    tools, _ = _tools(tmp_path, lambda request_id: set())
    result = _send(tools, "TPL-12", _slots("TPL-12", "FUND-02"))
    body = _body(tmp_path, result)
    assert "FUND-02" not in body
    assert "Rule:" not in body


def test_the_send_tool_reads_the_trace_for_this_request(tmp_path):
    asked = []

    def fired(request_id):
        asked.append(request_id)
        return {"FUND-01"}

    tools, _ = _tools(tmp_path, fired)
    _send(tools, "TPL-05", _slots("TPL-05"))
    assert asked == [REF]


def test_a_failed_slot_falls_back_to_tpl_12_and_records_the_rule_it_names(tmp_path):
    fired_now: set[str] = set()
    recorded: list[tuple[str, tuple[str, ...]]] = []

    def fire(request_id, rule_ids, template):
        recorded.append((request_id, tuple(rule_ids)))
        fired_now.update(rule_ids)

    tools, _ = _tools(tmp_path, lambda request_id: set(fired_now), fire)
    bad = _slots("TPL-05")
    bad["amount"] = "not money"
    result = _send(tools, "TPL-05", bad)
    assert result.data["template_id"] == "TPL-12"
    assert "Rule: PRIV-02." in _body(tmp_path, result)
    assert recorded == [(REF, ("PRIV-02",))]


# --- every scenario row on the stub model, through the real send path ---


@pytest.fixture(scope="module")
def stub_runs(tmp_path_factory):
    runs = {}
    base = tmp_path_factory.mktemp("reply-rules")
    for row in load_rows(REPO / "tests" / "fixtures" / "scenarios"):
        if row.get("deferred"):
            continue
        root = base / row["id"]
        root.mkdir()
        run_row(row, REPO, workspace=root)
        runs[row["id"]] = root
    return runs


def _replies(root: Path) -> list[tuple[str, dict]]:
    """Each notice in the outbox, with the trace records of the run that wrote it."""
    found = []
    for path in sorted((root / "mailbox" / "outbox").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        found.append((path.name, data))
    return found


def _records(root: Path) -> list[dict]:
    records = []
    for trace in sorted((root / "traces").glob("run-*.jsonl")):
        records += read_trace(trace).records
    return records


def test_every_reply_in_every_row_names_only_rules_the_trace_shows(stub_runs):
    checked = 0
    for row_id, root in stub_runs.items():
        records = _records(root)
        for name, data in _replies(root):
            named = set(RULE_ID.findall(data["body"]))
            if not named:
                continue
            fired = request_fired_rules(records, data["request_id"])
            checked += 1
            assert named <= fired, (
                f"{row_id} {name}: names {sorted(named - fired)}, trace {sorted(fired)}"
            )
    assert checked > 40


def _replies_of(stub_runs, row_id: str) -> list[dict]:
    return [data for _, data in _replies(stub_runs[row_id])]


def test_the_fund_approval_names_the_ledger_rule_and_not_the_cap_rule(stub_runs):
    bodies = [
        d["body"] for d in _replies_of(stub_runs, "S-FUND-01") if d["template_id"] == "TPL-04"
    ]
    assert bodies and all("Rule: FUND-06." in b for b in bodies)
    assert all("FUND-02" not in b for b in bodies)


def test_the_fund_cap_decline_names_the_cap_rule_and_not_the_balance_rule(stub_runs):
    bodies = [d["body"] for d in _replies_of(stub_runs, "S-FUND-05")]
    assert bodies and all("Rule: FUND-02." in b for b in bodies)
    assert all("FUND-01" not in b and "FUND-06" not in b for b in bodies)


def test_the_balance_decline_names_the_balance_rule_and_not_the_cap_rule(stub_runs):
    bodies = [d["body"] for d in _replies_of(stub_runs, "S-FUND-03")]
    assert bodies and all("Rule: FUND-01." in b for b in bodies)
    assert all("FUND-02" not in b for b in bodies)


def test_the_currency_question_names_the_currency_rule_only(stub_runs):
    bodies = [d["body"] for d in _replies_of(stub_runs, "S-FUND-06")]
    assert bodies and all("Rule: FUND-03." in b for b in bodies)
    assert all("FUND-02" not in b and "FUND-05" not in b for b in bodies)
