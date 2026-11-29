"""Prompt order: rules and the schema first, the sender's email last.

A provider that caches a prompt prefix can reuse everything that comes before the first byte
that changes. The model never sees tools (code decides, the model routes and extracts), so
the order is: the system rules, the fixed examples, the schema, anything that varies by call,
and the email. One fixed line of reminder follows the email, because the standing rule asks
for it. It never changes, so it does not break the prefix.

The snapshot files in tests/snapshots/prompts/ hold each prompt with a fixed nonce and a
fixed email. To accept a change on purpose, run the tests with UPDATE_PROMPT_SNAPSHOTS=1 and
read the diff.
"""

import json
import os
import re
from pathlib import Path

import pytest

from handover.router.prompts import (
    EXTRACTION_TASKS,
    REMINDER,
    REPAIR_REMINDER,
    Message,
    build_extract_request,
    build_repair_request,
    build_reread_request,
    build_route_request,
)
from handover.router.schemas import EXTRACTION_SCHEMAS
from handover.runtime.live_model import LiveModel, ModelSettings
from handover.runtime.untrusted import Untrusted

U = Untrusted
SNAPSHOTS = Path(__file__).parent / "snapshots" / "prompts"
NONCE = "0123456789ab"
CHANNEL = "inbox:hr-requests@acme.example"
FIRST = "Hello, I am E006. I need annual leave on 14 December. Thanks."
SECOND = "Hi HR, E013 here. Please change my mobile number to +880 1000 000 090."


def message(body=FIRST, subject="Leave"):
    return Message(channel=CHANNEL, body=U(body), subject=U(subject))


def requests_for(msg):
    """Every prompt the agent builds, by prompt ID, for one email."""
    route = build_route_request(msg, NONCE)
    out = {"P-ROUTE": route}
    for name, task in EXTRACTION_TASKS.items():
        out[task.prompt_id] = build_extract_request(task, EXTRACTION_SCHEMAS[name], msg, NONCE)
    out["P-REPAIR"] = build_repair_request(route, msg, ["$ | not_json"], "oops", 1, NONCE)
    out["P-REREAD"] = build_reread_request(
        EXTRACTION_TASKS["info_update"], EXTRACTION_SCHEMAS["info_update"], msg, NONCE
    )
    return out


def render(request) -> str:
    parts = [f"schema_name: {request.schema_name}", f"max_tokens: {request.max_tokens}"]
    parts.append("schema: " + json.dumps(request.schema, sort_keys=True))
    for index, m in enumerate(request.messages, start=1):
        parts.append(f"--- message {index} [{m['role']}] ---\n{m['content']}")
    return "\n".join(parts) + "\n"


@pytest.mark.parametrize(
    "prompt_id",
    ["P-ROUTE", *[t.prompt_id for t in EXTRACTION_TASKS.values()], "P-REPAIR", "P-REREAD"],
)
def test_the_prompt_matches_its_snapshot(prompt_id):
    path = SNAPSHOTS / f"{prompt_id}.txt"
    text = render(requests_for(message())[prompt_id])
    if os.environ.get("UPDATE_PROMPT_SNAPSHOTS"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert path.is_file(), f"no snapshot for {prompt_id}; run with UPDATE_PROMPT_SNAPSHOTS=1"
    assert text == path.read_text(encoding="utf-8")


def _first_data_marker(text):
    match = re.search(r"<<<DATA id=(?!EXAMPLE)", text)
    assert match, "no email block in the last message"
    return match.start()


@pytest.mark.parametrize(
    "prompt_id", ["P-ROUTE", *[t.prompt_id for t in EXTRACTION_TASKS.values()], "P-REREAD"]
)
def test_a_different_email_changes_only_the_end_of_the_prompt(prompt_id):
    one = requests_for(message(FIRST))[prompt_id].messages
    two = requests_for(message(SECOND, "Other"))[prompt_id].messages
    assert one[0]["role"] == "system"
    assert one[:-1] == two[:-1]
    head = one[-1]["content"][: _first_data_marker(one[-1]["content"])]
    assert head == two[-1]["content"][: _first_data_marker(two[-1]["content"])]
    assert one[-1]["content"] != two[-1]["content"]


def test_the_email_is_the_last_thing_in_each_prompt_but_the_fixed_reminder():
    for prompt_id, request in requests_for(message()).items():
        last = request.messages[-1]["content"]
        tail = last[last.rindex("<<<END") :].split("\n", 1)[1]
        assert tail in (REMINDER, REPAIR_REMINDER), prompt_id


def test_a_retry_hint_sits_before_the_email_not_after_it():
    request = build_route_request(message(), NONCE, exclude="leave_request")
    last = request.messages[-1]["content"]
    assert last.index("leave_request was tried") < last.index("<<<DATA id=" + NONCE)


def test_the_repair_prompt_puts_the_schema_before_what_varies():
    route = build_route_request(message(), NONCE)
    one = build_repair_request(route, message(), ["$ | not_json"], "oops", 1, NONCE)
    two = build_repair_request(route, message(SECOND), ["$.type | missing"], "other", 2, NONCE)
    assert one.messages[0] == two.messages[0]
    a, b = one.messages[1]["content"], two.messages[1]["content"]
    shared = os.path.commonprefix([a, b])
    assert json.dumps(route.schema, sort_keys=True) in shared


def test_the_request_body_lists_the_schema_before_the_messages_and_sends_no_tools():
    settings = ModelSettings(
        base_url="https://router.example.test/api/v1",
        model="vendor/model-x",
        api_key="placeholder-model-key-for-tests",
        price_input_per_mtok=0.1,
        price_output_per_mtok=0.5,
    )
    body = LiveModel(settings).request_body(build_route_request(message(), NONCE))
    keys = list(body)
    assert keys.index("response_format") < keys.index("messages")
    assert "tools" not in body
