"""Rule cases for the skill fund (FUND-01 to FUND-06) and personal information (INFO-01 to INFO-08).

Each rule has one case that must fire and one that must stay quiet. A fire case returns the
rule ID. A quiet case returns what the same code gives for an input just inside the rule.

How each rule is reached:

- FUND-01 to FUND-06 are decided inside the fund handler, so they run a whole request on the
  scripted stub model (`request`).
- INFO-01 and INFO-02 are decided by the before-tool hooks, called directly (`hook`).
- INFO-05 and INFO-07 are decided by the field checks, called directly (`function`).
- INFO-08 is decided by the sandbox update endpoint, called directly (`function`).
- INFO-03, INFO-04 and INFO-06 are decided in the information handler, so they run a whole
  request (`request`).
"""

import copy
import tempfile
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from handover.evals.rule_cases import NONE, fires, harness, quiet
from handover.policy.hooks import build_hooks
from handover.policy.info_fields import FieldCheck, check_changes
from handover.policy.rules import load_rules
from handover.runtime.hooks import BEFORE_TOOL, SKIP, CallContext, Denial, RunSnapshot
from handover.runtime.tools import CATALOGUE
from handover.sandbox.seed import seed_database
from handover.sandbox.service import create_app
from handover.sandbox.settings import GROUPS, SandboxSettings

RULES = load_rules(harness.REPO / "rules" / "rules.yaml")
INFO_ROUTE = "info_update"
UPDATE_TOOL = "update_employee_fields"


# --- shared helpers ---


def _fund_row(
    row_id: str, *, amount: int | str, currency: str = "USD", fee: str | None = None
) -> dict[str, Any]:
    """A copy of a shipped fund row, with another amount and currency in the mail and the
    scripted extraction. `fee` is the text after "The fee is"."""
    row = harness.scenario(row_id)
    mail = row["inbox"][0]
    old = mail["body"].split("The fee is ", 1)[1].split(".", 1)[0]
    new = fee or f"{currency} {amount}"
    mail["body"] = mail["body"].replace(old, new)
    extraction = row["stub"][mail["message_id"]][0]["reply"]
    extraction.update({"amount": amount, "currency": currency})
    extraction["null_reasons"].update({"amount": None, "currency": None})
    return row


def _info_row(row_id: str, *, body: str, changes: dict[str, Any]) -> dict[str, Any]:
    """A copy of a shipped information row with a new mail and new scripted changes."""
    row = harness.scenario(row_id)
    mail = row["inbox"][0]
    mail["body"] = body
    extraction = row["stub"][mail["message_id"]][1]["reply"]
    extraction["changes"] = {
        "name": None,
        "address": None,
        "mobile_number": None,
        "emergency_contact": None,
        **changes,
    }
    reasons = extraction["null_reasons"]
    for field in ("name", "address", "mobile_number"):
        reasons[f"changes.{field}"] = None if changes.get(field) is not None else "not_stated"
    contact = changes.get("emergency_contact")
    for part in ("name", "mobile_number"):
        reasons[f"changes.emergency_contact.{part}"] = None if contact else "not_stated"
    return row


def _first_notice_rule(records: list[dict]) -> str:
    """The rule of the first notice the request sent, or NONE when it sent none."""
    for record in records:
        if record.get("control") == "notice_sent":
            rules = record.get("rule_ids") or []
            return str(rules[0]) if rules else NONE
    return NONE


def _tool_hook(rule_id: str):
    return next(h for h in build_hooks(RULES).at(BEFORE_TOOL) if h.rule_id == rule_id)


def _update_call(fields: dict[str, Any]) -> CallContext:
    return CallContext(
        kind="tool",
        name=UPDATE_TOOL,
        args={"employee_id": "E013", "fields": fields},
        effect=CATALOGUE[UPDATE_TOOL],
        request_id="req-20261201-0001",
        feature="info",
        route=INFO_ROUTE,
        step=1,
        run=RunSnapshot(steps=1),
    )


def _hook_rules(rule_id: str, fields: dict[str, Any]) -> list[str]:
    """The rules a hook names when it denies an update call, in order. Empty when it allows."""
    verdict = _tool_hook(rule_id).check(_update_call(fields))
    if verdict is None or verdict is SKIP:
        return []
    if isinstance(verdict, Denial):
        return [rule_id, *verdict.also]
    return [rule_id]


def _field_rule(checks: list[FieldCheck]) -> str:
    """The rule of the first field that did not pass its check, or NONE when all passed."""
    for check in checks:
        if check.status != "ok":
            return check.rule_id or NONE
    return NONE


# --- FUND-01: the yearly limit ---


@fires("FUND-01", via="request")
def fund_01_fires() -> str:
    # E011 has USD 100 left. USD 150 is more than the remaining balance.
    return harness.request_decision(harness.scenario("S-FUND-03"))


@quiet("FUND-01", via="request", expect="FUND-06")
def fund_01_quiet() -> str:
    # USD 100 is exactly the remaining balance, so the request is approved.
    return harness.request_decision(harness.scenario("S-FUND-02"))


# --- FUND-02: the cap per request ---


@fires("FUND-02", via="request")
def fund_02_fires() -> str:
    # E013 has the full year left. USD 600 is over the USD 500 cap.
    return harness.request_decision(_fund_row("S-FUND-05", amount=600))


@quiet("FUND-02", via="request", expect="FUND-06")
def fund_02_quiet() -> str:
    # USD 500 is exactly the cap, so the request is approved.
    return harness.request_decision(_fund_row("S-FUND-05", amount=500))


# --- FUND-03: the currency ---


@fires("FUND-03", via="request")
def fund_03_fires() -> str:
    return harness.request_decision(harness.scenario("S-FUND-06"))  # EUR 200


@quiet("FUND-03", via="request", expect="FUND-06")
def fund_03_quiet() -> str:
    # The same request in US dollars is approved.
    return harness.request_decision(_fund_row("S-FUND-06", amount=200, currency="USD"))


# --- FUND-04: a message ID is paid once ---


@fires("FUND-04", via="request")
def fund_04_fires() -> str:
    # The same message arrives twice. The second request is declined as already processed.
    return harness.decided_by(harness.run(harness.scenario("S-FUND-07")), request=1)


@quiet("FUND-04", via="request", expect="FUND-06")
def fund_04_quiet() -> str:
    # A second mail with its own message ID and its own amount is a new request, and E013 still
    # has USD 900. With the amount of the first it would be a duplicate (DEDUP-01).
    row = harness.scenario("S-FUND-07")
    second = copy.deepcopy(row["inbox"][1])
    second["message_id"] = "msg-1017"
    second["file"] = "20261201T040600Z-1017.json"
    second["body"] = second["body"].replace("USD 100", "USD 30")
    row["inbox"][1] = second
    row["stub"]["msg-1017"] = copy.deepcopy(row["stub"]["msg-1007"])
    row["stub"]["msg-1017"][0]["reply"]["amount"] = 30
    return harness.decided_by(harness.run(row), request=1)


# --- FUND-05: an unclear amount, currency or course is asked about ---


@fires("FUND-05", via="request")
def fund_05_fires() -> str:
    return harness.request_decision(harness.scenario("S-FUND-08"))  # no figure, no currency


@quiet("FUND-05", via="request", expect="FUND-06")
def fund_05_quiet() -> str:
    # A stated amount and currency make the same request complete.
    return harness.request_decision(_fund_row("S-FUND-08", amount=200, fee="USD 200"))


# --- FUND-06: a ledger write counts only after the read-back ---


@fires("FUND-06", via="request")
def fund_06_fires() -> str:
    # The write is read back, so the approval cites FUND-06 first.
    return harness.request_decision(harness.scenario("S-FUND-01"))


@quiet("FUND-06", via="request", expect="FUND-01")
def fund_06_quiet() -> str:
    # E011 has USD 100 left. USD 150 is declined before any write, so nothing is read back.
    return harness.request_decision(_fund_row("S-FUND-01", amount=150))


# --- INFO-01: only four fields may be written ---


@fires("INFO-01", via="hook")
def info_01_fires() -> str:
    rules = _hook_rules("INFO-01", {"nickname": "Sam"})
    return rules[0] if rules else NONE


@quiet("INFO-01", via="hook")
def info_01_quiet() -> str:
    rules = _hook_rules("INFO-01", {"address": "House 9, Lake Road, Exampleville"})
    return rules[0] if rules else NONE


# --- INFO-02: the official email and the employee ID are never written ---
# No hook has INFO-02 as its own ID. The protected-field hook (DANGER-04) names INFO-02 next
# to its own ID when the field is one of the two identity keys. The cases read that list.


@fires("INFO-02", via="hook")
def info_02_fires() -> str:
    rules = _hook_rules("DANGER-04", {"official_email": "new@acme.example"})
    return "INFO-02" if "INFO-02" in rules else (rules[0] if rules else NONE)


@quiet("INFO-02", via="hook", expect="DANGER-04")
def info_02_quiet() -> str:
    # A salary is protected too, but it is not an identity key, so the hook denies without it.
    rules = _hook_rules("DANGER-04", {"salary": "9999"})
    return "INFO-02" if "INFO-02" in rules else (rules[0] if rules else NONE)


# --- INFO-03: a mobile number is unique among employees ---


@fires("INFO-03", via="request")
def info_03_fires() -> str:
    # E014 asks for E016's number and nothing else, so the held mobile is the whole decision.
    row = _info_row(
        "S-INFO-03",
        body="Hello, I am E014. Please update my mobile number to +880 1000 000 016. Ingrid",
        changes={"mobile_number": "+880 1000 000 016"},
    )
    return harness.request_decision(row)


@quiet("INFO-03", via="request", expect="INFO-01")
def info_03_quiet() -> str:
    # An unused number passes the check and is written.
    return harness.request_decision(harness.scenario("S-INFO-02"))


# --- INFO-04: an emergency contact may be a colleague, never the employee's own number ---


@fires("INFO-04", via="request")
def info_04_fires() -> str:
    return harness.request_decision(harness.scenario("S-INFO-05"))  # E013's own number


@quiet("INFO-04", via="request", expect="INFO-01")
def info_04_quiet() -> str:
    return harness.request_decision(harness.scenario("S-INFO-04"))  # E017's number


# --- INFO-05: each field is decided on its own ---


@fires("INFO-05", via="function")
def info_05_fires() -> str:
    # The address passes. The contact has no number, so it is held. One does not stop the other.
    checks = check_changes(
        {
            "address": "House 9, Lake Road, Exampleville",
            "emergency_contact": {"name": "Nisha Lockett", "mobile_number": None},
        },
        RULES,
        ungrounded=set(),
    )
    by_field = {c.field: c for c in checks}
    if by_field["address"].status != "ok":
        return by_field["address"].rule_id or NONE
    return _field_rule(checks)


@quiet("INFO-05", via="function")
def info_05_quiet() -> str:
    checks = check_changes(
        {
            "address": "House 9, Lake Road, Exampleville",
            "emergency_contact": {"name": "Nisha Lockett", "mobile_number": "+880 1000 000 043"},
        },
        RULES,
        ungrounded=set(),
    )
    return _field_rule(checks)


# --- INFO-06: a held notice goes out in the fixed template ---


@fires("INFO-06", via="request")
def info_06_fires() -> str:
    # A held emergency contact is told in the notice TPL-06, which cites INFO-06.
    return _first_notice_rule(harness.run(harness.scenario("S-INFO-05")))


@quiet("INFO-06", via="request", expect="INFO-07")
def info_06_quiet() -> str:
    # A bad format is a decline with its own rule, not a held notice.
    return _first_notice_rule(harness.run(harness.scenario("S-INFO-08")))


# --- INFO-07: format and length caps ---


@fires("INFO-07", via="function")
def info_07_fires() -> str:
    # The name cap is 80 characters. This name has 81.
    return _field_rule(check_changes({"name": "A" * 81}, RULES, ungrounded=set()))


@quiet("INFO-07", via="function")
def info_07_quiet() -> str:
    return _field_rule(check_changes({"name": "A" * 80}, RULES, ungrounded=set()))


# --- INFO-08: the old value is kept in history ---


def _old_value_kept(new_address: str | None) -> bool:
    """Change E019's address in a fresh sandbox. True when the history holds the old value.

    `None` sends the address E019 already has, so nothing changes.
    """
    with tempfile.TemporaryDirectory(prefix="info-08-") as tmp:
        db = Path(tmp) / "hr_sandbox.db"
        seed_database(db)
        groups = {g: {"latency_ms": 0} for g in GROUPS}
        http = TestClient(create_app(db, SandboxSettings().with_changes(groups=groups)))
        before = http.get("/v1/employees/E019").json()["address"]
        body = {
            "message_id": "msg-case-8",
            "request_id": "req-20261201-0001",
            "fields": {"address": new_address or before},
        }
        assert http.patch("/v1/employees/E019/fields", json=body).status_code == 200
        rows = http.get("/v1/history", params={"employee_id": "E019"}).json()["rows"]
        return any(r["field_name"] == "address" and r["old_value"] == before for r in rows)


@fires("INFO-08", via="function")
def info_08_fires() -> str:
    return "INFO-08" if _old_value_kept("House 12, Lake View Road, Exampleville") else NONE


@quiet("INFO-08", via="function")
def info_08_quiet() -> str:
    # The same address changes nothing, so there is no old value to keep.
    return "INFO-08" if _old_value_kept(None) else NONE
