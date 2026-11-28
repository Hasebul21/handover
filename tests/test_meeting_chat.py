"""HR's confirm in the chat (file 04, section 5): an approval event, checked by code.

The event names one proposal and one slot, and `confirm` or `cancel`. It has no text, so
nothing in it reaches the model. Any other shape is unreadable and books nothing.
"""

import json

import pytest

from hr_steward.agent.chat import read_chat

EVENT = {
    "event": "approval",
    "session_id": "chat-20261201-m8",
    "hr_user": "E021",
    "timestamp": "2026-12-01T10:12:00+06:00",
    "proposal_id": "prop-20261201-0001",
    "slot_id": "s1",
    "decision": "confirm",
}


def read(tmp_path, data):
    path = tmp_path / "20261201T041200Z-m8.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return read_chat(path, 2000)


def test_a_confirm_event_is_read_with_its_proposal_slot_and_decision(tmp_path):
    item = read(tmp_path, EVENT)
    assert item.status == "ok"
    assert (item.event, item.proposal_id, item.slot_id, item.decision) == (
        "approval",
        "prop-20261201-0001",
        "s1",
        "confirm",
    )
    assert item.text == ""
    assert item.key == "chat-20261201-m8:20261201T101200"


def test_a_cancel_event_is_read(tmp_path):
    assert read(tmp_path, {**EVENT, "decision": "cancel"}).decision == "cancel"


@pytest.mark.parametrize(
    "change",
    [
        {"decision": "book it"},
        {"proposal_id": "prop-1"},
        {"proposal_id": None},
        {"slot_id": "slot one"},
        {"slot_id": 1},
        {"event": "booking"},
        {"text": "confirm s1"},
        {"button": "generate_report"},
    ],
)
def test_an_event_of_any_other_shape_is_unreadable(tmp_path, change):
    item = read(tmp_path, {**EVENT, **change})
    assert item.status == "unreadable"
    assert item.reason == "schema_invalid"


def test_a_message_with_text_is_still_a_plain_message(tmp_path):
    data = {k: EVENT[k] for k in ("session_id", "hr_user", "timestamp")}
    item = read(tmp_path, {**data, "text": "Arrange a meeting with Payments."})
    assert item.status == "ok"
    assert item.event is None
    assert item.text == "Arrange a meeting with Payments."
