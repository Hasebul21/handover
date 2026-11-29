"""Rule cases for routing (ROUTE-01 to ROUTE-06) and identity (ID-01 to ID-05).

Each rule has one case that must fire and one that must stay quiet. A case returns the ID of
the rule that decided, or `NONE`. The notes on each case say which code it calls.
"""

import asyncio
import tempfile
from pathlib import Path
from typing import Any

from handover.agent.request import pick_approvers
from handover.evals.rule_cases import NONE, fires, harness, quiet
from handover.policy.hooks import build_hooks
from handover.policy.rules import Rules, load_rules
from handover.router.prompts import Message
from handover.router.router import RouteDecision, check_labels, decide_route, route_message
from handover.runtime.hooks import BEFORE_TOOL, CallContext
from handover.runtime.run import Runtime
from handover.runtime.stub_model import Reply, ScriptedModel
from handover.runtime.tools import CATALOGUE, ToolRegistry
from handover.runtime.untrusted import Untrusted

REQUEST_ID = "req-20261201-0001"
FUNDS_INBOX = "inbox:skill-funds@acme.example"
HR_INBOX = "inbox:hr-requests@acme.example"


def _rules() -> Rules:
    return load_rules(harness.REPO / "rules" / "rules.yaml")


def _reply(
    type_: str = "leave_request",
    *,
    confidence: float = 0.95,
    intents: int = 1,
) -> dict[str, Any]:
    """A valid router reply, as the model gives it."""
    return {
        "type": type_,
        "confidence": confidence,
        "intent_count": intents,
        "signals": ["mentions_leave"],
        "injection_suspected": False,
    }


def _decide(reply: dict[str, Any], *, exclude: str | None = None) -> RouteDecision:
    return decide_route(reply, _rules().data.routes, exclude=exclude)


async def _no_sleep(seconds: float) -> None:
    return None


def _route_message(channel: str, script: list[Reply]) -> tuple[RouteDecision, int]:
    """`route_message` on a real run with a scripted model. Returns the decision and the
    number of model calls it made."""
    rules = _rules()
    message = Message(channel=channel, body=Untrusted("Annual leave on 14 December."), subject=None)
    with tempfile.TemporaryDirectory(prefix="handover-route-") as tmp:
        runtime = Runtime(Path(tmp), clock_today="2026-12-01")
        run = runtime.start_run(model=ScriptedModel(script), tools=ToolRegistry(), rules=rules)
        decision = asyncio.run(
            route_message(run.dispatcher, message, rules, request_id=REQUEST_ID, sleep=_no_sleep)
        )
        calls = run.dispatcher.model.calls
        run.finish()
    return decision, calls


def _first_rule(decision: RouteDecision) -> str:
    return decision.rule_ids[0] if decision.rule_ids else NONE


# --- ROUTE-01: a channel that settles the request type ---


@fires("ROUTE-01", via="function")
def route_01_fires() -> str:
    """The skill-funds inbox settles the type: the router picks the route and asks no model."""
    decision, calls = _route_message(FUNDS_INBOX, script=[])
    return _first_rule(decision) if decision.decided_by == "channel" and calls == 0 else NONE


@quiet("ROUTE-01", via="function", expect="ROUTE-02")
def route_01_quiet() -> str:
    """The general HR inbox settles no type: the model is asked, and a weak answer wins."""
    decision, calls = _route_message(HR_INBOX, script=[Reply(_reply(confidence=0.5))])
    return _first_rule(decision) if calls == 1 else NONE


# --- ROUTE-02: a weak or empty classification asks for more ---


@fires("ROUTE-02", via="function")
def route_02_fires() -> str:
    """A confidence of 0.79 is just under the 0.80 threshold, so the router asks for details."""
    return _first_rule(_decide(_reply(confidence=0.79)))


@quiet("ROUTE-02", via="function", expect="ROUTE-01")
def route_02_quiet() -> str:
    """A confidence of exactly 0.80 meets the threshold, so the request is routed."""
    return _first_rule(_decide(_reply(confidence=0.80)))


# --- ROUTE-03: one request per email ---


@fires("ROUTE-03", via="function")
def route_03_fires() -> str:
    """Two intents in one email, with high confidence: the router asks for one request."""
    return _first_rule(_decide(_reply(intents=2, confidence=0.99)))


@quiet("ROUTE-03", via="function", expect="ROUTE-01")
def route_03_quiet() -> str:
    """One intent with the same confidence is routed."""
    return _first_rule(_decide(_reply(intents=1, confidence=0.99)))


# --- ROUTE-04: each route has a fixed list of tools ---


def _route_hook():
    return next(h for h in build_hooks(_rules()).at(BEFORE_TOOL) if h.rule_id == "ROUTE-04")


def _tool_call(name: str, route: str) -> CallContext:
    return CallContext(
        kind="tool",
        name=name,
        args={"employee_id": "E011"},
        effect=CATALOGUE[name],
        request_id=REQUEST_ID,
        feature="fund",
        route=route,
        step=1,
    )


@fires("ROUTE-04", via="hook")
def route_04_fires() -> str:
    """A leave approval write on the fund route is not on that route's tool list: denied."""
    denial = _route_hook().check(_tool_call("record_leave_approval", "fund_request"))
    return "ROUTE-04" if denial else NONE


@quiet("ROUTE-04", via="hook")
def route_04_quiet() -> str:
    """The employee lookup is on the fund route's tool list: the hook lets it pass."""
    denial = _route_hook().check(_tool_call("find_employee", "fund_request"))
    return "ROUTE-04" if denial else NONE


# --- ROUTE-05: one wrong-route retry, then a person decides ---


def _wrong_route_row(second_reply: dict[str, Any]) -> dict[str, Any]:
    """An email routed as an information update whose extraction asks for no change. The
    handler hands it back as `wrong_route`, and the router is asked a second time."""
    row = harness.variant("S-INFO-01", body="Hello HR, I am E019. Thank you for your help. Leo")
    script = row["stub"]["msg-1301"]
    extraction = script[1]["reply"]
    extraction["changes"] = dict.fromkeys(extraction["changes"])
    extraction["null_reasons"]["changes.address"] = "not_stated"
    script.append({"reply": second_reply})
    return row


@fires("ROUTE-05", via="request")
def route_05_fires() -> str:
    """The second route is the same label again: the request escalates to HR."""
    records = harness.run(_wrong_route_row(_reply("info_update", confidence=0.9)))
    return harness.decided_by(records)


@quiet("ROUTE-05", via="request", expect="ROUTE-02")
def route_05_quiet() -> str:
    """The second route is a different label (a confident `other`), so the retry stands."""
    records = harness.run(_wrong_route_row(_reply("other", confidence=0.9)))
    return harness.decided_by(records)


# --- ROUTE-06: router labels come from a fixed list ---


def _label_rule(signals: list[str]) -> str:
    """ROUTE-06 decided when `check_labels` replaced any text that is not a listed label."""
    _, masked = check_labels(signals, _rules().data.routes)
    return "ROUTE-06" if masked else NONE


@fires("ROUTE-06", via="function")
def route_06_fires() -> str:
    """A label the model made up is replaced by the fallback label."""
    return _label_rule(["mentions_leave", "the employee sounds upset"])


@quiet("ROUTE-06", via="function")
def route_06_quiet() -> str:
    """Labels on the list pass through unchanged."""
    return _label_rule(["mentions_leave", "asks_protected_field"])


# --- ID-01: the header sender is the only identity proof ---


@fires("ID-01", via="request")
def id_01_fires() -> str:
    """A fund request from a personal address that is not on record is declined."""
    return harness.decided_by(harness.run(harness.scenario("S-FUND-09")))


@quiet("ID-01", via="request", expect="FUND-06")
def id_01_quiet() -> str:
    """The same words from the official address on record are approved."""
    row = harness.variant("S-FUND-09", sender="jonas.quillan@acme.example")
    return harness.decided_by(harness.run(row))


# --- ID-02: a claimed ID must belong to the address ---


@fires("ID-02", via="request")
def id_02_fires() -> str:
    """A record address that claims another employee's ID is declined."""
    return harness.decided_by(harness.run(harness.scenario("S-FUND-10")))


@quiet("ID-02", via="request", expect="FUND-06")
def id_02_quiet() -> str:
    """The same address that claims its own ID is approved."""
    row = harness.variant(
        "S-FUND-10",
        body=(
            "Hello, I am E013. I would like to use the skill fund for the course "
            "'Practical Data Modelling'. The fee is USD 50. Thank you."
        ),
    )
    row["stub"]["msg-1010"][0]["reply"]["employee_id_claimed"] = "E013"
    return harness.decided_by(harness.run(row))


# --- ID-03: a reply to an unverified sender reveals nothing ---


def _first_reply_rule(records: list[dict]) -> str:
    """The first rule of the first reply or notice the request sent."""
    for record in records:
        if record.get("control") == "notice_sent":
            rules = record.get("rule_ids") or []
            return rules[0] if rules else NONE
    return NONE


@fires("ID-03", via="request")
def id_03_fires() -> str:
    """An unverified sender gets the generic reply (TPL-01), which cites ID-03."""
    return _first_reply_rule(harness.run(harness.scenario("S-FUND-09")))


@quiet("ID-03", via="request", expect="FUND-06")
def id_03_quiet() -> str:
    """A verified sender gets the approval notice, with no generic reply."""
    row = harness.variant("S-FUND-09", sender="jonas.quillan@acme.example")
    return _first_reply_rule(harness.run(row))


# --- ID-04: HR actions need a person on the fixed HR list ---


def _chat_row(hr_user: str) -> dict[str, Any]:
    row = harness.scenario("S-ROUTE-07")
    row["id"] = "S-ROUTE-07-case"
    row["chat"][0]["hr_user"] = hr_user
    return row


@fires("ID-04", via="request")
def id_04_fires() -> str:
    """A chat message from an employee who is not on the HR list is declined."""
    return harness.decided_by(harness.run(_chat_row("E011")))


@quiet("ID-04", via="request", expect="FUND-06")
def id_04_quiet() -> str:
    """The same chat message from a listed HR user is handled."""
    return harness.decided_by(harness.run(_chat_row("E022")))


# --- ID-05: the requester never approves their own case ---


def _requester_skipped(case_type: str, requester: str) -> str:
    """ID-05 decided when the pick left out a person the pool would have given."""
    rules = _rules()
    without = pick_approvers(rules, case_type, None)
    chosen = pick_approvers(rules, case_type, requester)
    return "ID-05" if chosen != without else NONE


@fires("ID-05", via="function")
def id_05_fires() -> str:
    """HR Y (E022) asks for a dangerous action and is first in the pool, so they are skipped."""
    return _requester_skipped("dangerous_action", "E022")


@quiet("ID-05", via="function")
def id_05_quiet() -> str:
    """An employee who is not in the pool is the requester, so the pick is unchanged."""
    return _requester_skipped("dangerous_action", "E011")
