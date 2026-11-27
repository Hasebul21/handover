"""The outbox and case tools: each write is rendered or saved once and can be read back."""

import asyncio
import json
from pathlib import Path

import pytest

from hr_steward.agent.cases import CaseStore
from hr_steward.mailbox.outbox import Outbox
from hr_steward.policy.rules import load_rules
from hr_steward.runtime.tools import ToolError
from hr_steward.tools.files import FileTools

RULES = load_rules(Path(__file__).resolve().parents[1] / "rules" / "rules.yaml")
REF = "req-20261201-0001"
SLOTS = {
    "first_name": "Daniel",
    "amount": 50.0,
    "currency": "USD",
    "remaining_balance": 50.0,
    "request_ref": REF,
}


@pytest.fixture
def tools(tmp_path):
    return FileTools(
        outbox=Outbox(tmp_path / "outbox", ["acme.example", "mail.example"]),
        cases=CaseStore(tmp_path / "cases"),
        rules=RULES,
        run_id=lambda: "run-20261201-0001",
    )


def send(tools, **change):
    args = {
        "address": "daniel.ashby@acme.example",
        "template": "TPL-04",
        "slots": SLOTS,
        "kind": "reply",
        "key": f"{REF}-reply",
        "request_id": REF,
        "in_reply_to": "msg-1001",
    }
    args.update(change)
    return asyncio.run(tools.send_message(args))


def test_a_reply_is_rendered_in_code_and_written_once(tools, tmp_path):
    first = send(tools)
    second = send(tools)

    files = list((tmp_path / "outbox").glob("*.json"))
    assert len(files) == 1
    body = json.loads(files[0].read_text())
    assert body["template_id"] == "TPL-04"
    assert body["body"].startswith("Hello Daniel. Your skill development fund request for 50.00")
    assert first.data["written"] is True and second.data["written"] is False
    assert first.data["sha256"] == second.data["sha256"]


def test_a_bad_slot_sends_the_tpl_12_fallback(tools, tmp_path):
    out = send(tools, slots={**SLOTS, "amount": "lots"})
    assert out.data["template_id"] == "TPL-12" and out.data["fallback_from"] == "TPL-04"


def test_the_read_back_matches_only_the_written_bytes(tools, tmp_path):
    out = send(tools)
    ok = asyncio.run(tools.read_message({"path": out.data["path"], "sha256": out.data["sha256"]}))
    bad = asyncio.run(tools.read_message({"path": out.data["path"], "sha256": "0" * 64}))
    gone = asyncio.run(tools.read_message({"path": "nothing.json", "sha256": "0" * 64}))

    assert ok.data == {"matches": True}
    assert bad.data == {"matches": False} and gone.data == {"matches": False}
    with pytest.raises(ToolError):
        asyncio.run(tools.read_message({"path": "../cases/x.json", "sha256": "0"}))


def test_an_address_outside_the_sandbox_is_never_written(tools, tmp_path):
    with pytest.raises(ValueError):
        send(tools, address="someone@outside.example")
    assert not list((tmp_path / "outbox").glob("*.json"))


def test_a_case_is_saved_and_read_back_by_owner_and_id(tools):
    case = {
        "case_id": "CASE-20261201-0001",
        "case_type": "tool_failure",
        "requester": {"employee_id": "E011", "verified": True},
        "detail": {},
    }
    saved = asyncio.run(tools.save_case({"case": case}))
    ok = asyncio.run(
        tools.read_case(
            {
                "owner": saved.data["owner"],
                "case_id": "CASE-20261201-0001",
                "sha256": saved.data["sha256"],
            }
        )
    )
    other = asyncio.run(
        tools.read_case(
            {"owner": "E013", "case_id": "CASE-20261201-0001", "sha256": saved.data["sha256"]}
        )
    )

    assert saved.data["owner"] == "E011"
    assert ok.data == {"matches": True} and other.data == {"matches": False}
