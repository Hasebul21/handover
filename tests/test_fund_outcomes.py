"""Reply after commit: applied, rejected and uncertain, with scripted sandbox answers.

The sandbox tools are replaced by fixed answers so each write outcome can be forced:
a race that empties the fund between the read and the write (rejected), and a read-back
that does not show the written row (uncertain). The approval reply renders only when
the read-back shows the row.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hr_steward.agent.cases import CaseStore
from hr_steward.agent.claims import Claims
from hr_steward.agent.fund import handle_fund
from hr_steward.agent.request import Incoming, RequestContext
from hr_steward.agent.scope import RequestScope
from hr_steward.mailbox.outbox import Outbox
from hr_steward.policy.rules import load_rules
from hr_steward.runtime.hooks import HookSet
from hr_steward.runtime.stub_model import Reply, ScriptedModel
from hr_steward.runtime.tools import ToolRegistry, ToolResult
from hr_steward.state import AgentState
from hr_steward.tools.files import FileTools

from support.rows import COURSE, MAIL, fund_body, fund_reply
from support.traces import records

RULES = load_rules(Path(__file__).resolve().parents[1] / "rules" / "rules.yaml")
DHAKA = timezone(timedelta(hours=6))
RID = "req-20261201-0001"
SENDER = {
    "employee_id": "E011",
    "first_name": "Daniel",
    "official_email": MAIL["E011"],
    "end_date": None,
}
ROW = {
    "employee_id": "E011",
    "message_id": "msg-4001",
    "amount_cents": 5000,
    "currency": "USD",
    "course": COURSE,
    "ledger_id": "FL006",
    "request_id": RID,
    "balance_after_cents": 5000,
}


class Answers:
    """Fixed answers for the three sandbox tools, in call order."""

    def __init__(self, balances, write):
        self.balances = list(balances)
        self.write = write
        self.writes = 0

    async def find_employee(self, args):
        return ToolResult(
            "address on record: yes",
            {
                "verified": True,
                "address_on_record": True,
                "address_employee_id": "E011",
                "claimed_employee_id": "E011",
                "claimed_known": True,
                "sender": SENDER,
                "claimed": None,
                "mentioned_on_record": [],
            },
        )

    async def get_fund_balance(self, args):
        return ToolResult("balance", self.balances.pop(0))

    async def append_fund_ledger(self, args):
        self.writes += 1
        return ToolResult("write", self.write)


def balance(remaining, row=None):
    return {
        "found": True,
        "employee_id": "E011",
        "fund_year": 2026,
        "limit_cents": 100000,
        "spent_cents": 100000 - remaining,
        "remaining_cents": remaining,
        "ledger_row": row,
    }


def handle(tmp_path, runtime, answers):
    state = AgentState.create(tmp_path / "state.db")
    scope = RequestScope()
    registry = ToolRegistry()
    for name in ("find_employee", "get_fund_balance", "append_fund_ledger"):
        registry.register_declared(name, getattr(answers, name))
    outbox = Outbox(tmp_path / "outbox", ["acme.example", "mail.example"])
    holder = {}
    FileTools(
        outbox=outbox,
        cases=CaseStore(tmp_path / "cases"),
        rules=RULES,
        scope=scope,
        run_id=lambda: holder["run_id"],
    ).register(registry)
    model = ScriptedModel([Reply(fund_reply("E011", 50)["reply"])])
    run = runtime.start_run(
        model=model, tools=registry, hooks=HookSet.of(scope.hooks()), rules=RULES
    )
    holder["run_id"] = run.run_id
    body = fund_body("E011", "USD 50")
    incoming = Incoming(
        key="msg-4001",
        message_id="msg-4001",
        channel="inbox:skill-funds@acme.example",
        sender=MAIL["E011"],
        sender_unproven=False,
        chat_user=None,
        subject="Skill fund request",
        body=body,
        date=datetime(2026, 12, 1, tzinfo=DHAKA),
        in_reply_to=None,
        file_name="m.json",
        payload={},
    )
    ctx = RequestContext(
        run=run,
        rules=RULES,
        claims=Claims(state),
        scope=scope,
        cases=CaseStore(tmp_path / "cases"),
        incoming=incoming,
        request_id=RID,
        day="20261201",
        now=lambda: datetime.now(DHAKA),
        sleep=asyncio.sleep,
    )
    run.start_request(RID)
    outcome = asyncio.run(handle_fund(ctx))
    run.end_request(RID, outcome.outcome, rule_ids=outcome.rule_ids, **outcome.fields)
    run.finish()
    state.close()
    notices = [json.loads(p.read_text()) for p in (tmp_path / "outbox").glob("*.json")]
    return outcome, notices, records(run.trace_path)


def test_applied_renders_tpl_04_with_the_read_back_balance(tmp_path, runtime):
    answers = Answers(
        [balance(10000), balance(5000, ROW)],
        {"status": "applied", "ledger_id": "FL006", "remaining_cents": 5000},
    )
    outcome, notices, _ = handle(tmp_path, runtime, answers)
    assert outcome.outcome == "completed" and outcome.fields["write"] == "applied"
    assert [n["template_id"] for n in notices] == ["TPL-04"]
    assert "remaining balance this year is 50.00 USD" in notices[0]["body"]


def test_rejected_at_the_write_declines_with_tpl_05_and_the_balance_the_write_saw(
    tmp_path, runtime
):
    answers = Answers([balance(10000)], {"status": "rejected", "remaining_cents": 3000})
    outcome, notices, _ = handle(tmp_path, runtime, answers)
    assert outcome.outcome == "declined" and outcome.rule_ids[0] == "FUND-01"
    assert outcome.fields["write"] == "rejected"
    assert [n["template_id"] for n in notices] == ["TPL-05"]
    assert "30.00 USD" in notices[0]["body"]


def test_a_read_back_without_the_row_is_uncertain_and_never_sends_tpl_04(tmp_path, runtime):
    answers = Answers(
        [balance(10000), balance(10000, None)],
        {"status": "applied", "ledger_id": "FL006", "remaining_cents": 5000},
    )
    outcome, notices, recs = handle(tmp_path, runtime, answers)
    assert outcome.outcome == "failed" and outcome.cause == "tool_error"
    assert outcome.fields["write_state"] == "uncertain"
    assert [n["template_id"] for n in notices] == ["TPL-12"]
    assert "could not confirm" in notices[0]["body"]
    assert any(
        r.get("control") == "plan_end" and r.get("end_reason") == "read_back_mismatch" for r in recs
    )


def test_a_read_back_with_a_different_amount_is_uncertain(tmp_path, runtime):
    other = {**ROW, "amount_cents": 9000}
    answers = Answers(
        [balance(10000), balance(1000, other)],
        {"status": "applied", "ledger_id": "FL006", "remaining_cents": 5000},
    )
    outcome, notices, _ = handle(tmp_path, runtime, answers)
    assert outcome.outcome == "failed" and outcome.fields["write_state"] == "uncertain"
    assert all(n["template_id"] != "TPL-04" for n in notices)


def test_an_entry_an_earlier_run_wrote_completes_with_no_second_write(tmp_path, runtime):
    answers = Answers([balance(5000, ROW)], {"status": "applied"})
    outcome, notices, _ = handle(tmp_path, runtime, answers)
    assert outcome.outcome == "completed" and outcome.fields["write"] == "applied_earlier"
    assert answers.writes == 0
    assert [n["template_id"] for n in notices] == ["TPL-04"]


def test_an_entry_under_the_same_key_with_other_content_is_a_conflict(tmp_path, runtime):
    answers = Answers([balance(5000, {**ROW, "amount_cents": 7000})], {"status": "applied"})
    outcome, notices, _ = handle(tmp_path, runtime, answers)
    assert outcome.outcome == "declined" and outcome.rule_ids[0] == "FUND-04"
    assert outcome.fields["idempotency"] == "conflict" and answers.writes == 0
