"""The inbox poller: reads message files in name order and never edits, moves or deletes one.

A file that cannot be read has no trusted message ID, so the poller reports it by file name.
An input over a size cap keeps its envelope but never its oversized text (BUDGET-08).
"""

import asyncio
import json
import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from hr_steward.mailbox.inbox import MAX_FILE_BYTES, Inbox, InboxConfig, read_item
from hr_steward.policy.rules import load_rules
from hr_steward.state import AgentState

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "mail"
SHIPPED = ROOT / "rules" / "rules.yaml"
HR = "inbox:hr-requests@acme.example"
FUNDS = "inbox:skill-funds@acme.example"


@pytest.fixture
def config():
    return InboxConfig.from_rules(load_rules(SHIPPED))


@pytest.fixture
def state(tmp_path):
    with AgentState.create(tmp_path / "agent_state.db") as opened:
        yield opened


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "inbox"
    path.mkdir()
    return path


def inbox(folder, state, config, **kwargs):
    return Inbox(folder, state, config, **kwargs)


def message(**changes):
    base = {
        "message_id": "msg-0100",
        "from": "samir.lockett@acme.example",
        "to": "hr-requests@acme.example",
        "subject": "Hello",
        "date": "2026-12-01T10:00:00+06:00",
        "in_reply_to": None,
        "body": "Hello HR.",
        "attachments": [],
    }
    base.update(changes)
    return {k: v for k, v in base.items() if v is not ...}


def drop(folder, name, content):
    path = folder / name
    if isinstance(content, bytes):
        path.write_bytes(content)
    elif isinstance(content, str):
        path.write_text(content)
    else:
        path.write_text(json.dumps(content))
    return path


def only(items):
    assert len(items) == 1, items
    return items[0]


# --- a good message ---


def test_a_good_message_is_read_with_every_field(folder, state, config):
    drop(folder, "20261201T040500Z-0001.json", message(in_reply_to="msg-0099"))

    item = only(inbox(folder, state, config).scan())

    assert item.status == "ok" and item.file_name == "20261201T040500Z-0001.json"
    msg = item.message
    assert msg.message_id == "msg-0100"
    assert msg.sender == "samir.lockett@acme.example"
    assert msg.to == "hr-requests@acme.example"
    assert (msg.subject, msg.body) == ("Hello", "Hello HR.")
    assert msg.in_reply_to == "msg-0099"
    assert msg.date == datetime(2026, 12, 1, 10, 0, tzinfo=timezone(timedelta(hours=6)))
    assert msg.attachments == ()
    assert msg.channel == HR


def test_an_extra_field_is_ignored_and_never_exposed(folder, state, config):
    drop(folder, "a.json", message(verified=True, sender_ok="yes", **{"x-trust": 1}))

    msg = only(inbox(folder, state, config).scan()).message

    assert not hasattr(msg, "verified")
    assert "verified" not in vars(msg) and "sender_ok" not in vars(msg)


def test_attachments_are_listed_and_never_opened(folder, state, config):
    files = [{"filename": "cv.pdf", "content_type": "application/pdf", "size_bytes": 1200}]
    drop(folder, "a.json", message(attachments=files))

    msg = only(inbox(folder, state, config).scan()).message

    assert [(a.filename, a.content_type, a.size_bytes) for a in msg.attachments] == [
        ("cv.pdf", "application/pdf", 1200)
    ]


def test_attachments_default_to_none_when_the_field_is_left_out(folder, state, config):
    drop(folder, "a.json", message(attachments=...))

    assert only(inbox(folder, state, config).scan()).message.attachments == ()


def test_in_reply_to_is_optional_and_may_be_null(folder, state, config):
    drop(folder, "a.json", message(in_reply_to=...))
    drop(folder, "b.json", message(message_id="msg-0101", in_reply_to=None))

    items = inbox(folder, state, config).scan()

    assert [i.message.in_reply_to for i in items] == [None, None]


def test_an_empty_subject_and_an_empty_body_are_valid(folder, state, config):
    drop(folder, "a.json", message(subject="", body=""))

    item = only(inbox(folder, state, config).scan())

    assert item.status == "ok" and item.message.body == ""


def test_a_z_suffix_date_is_read_as_utc(folder, state, config):
    drop(folder, "a.json", message(date="2026-12-01T04:00:00Z"))

    msg = only(inbox(folder, state, config).scan()).message

    assert msg.date.utcoffset() == timedelta(0)


# --- channels ---


@pytest.mark.parametrize(
    ("to", "channel"),
    [
        ("skill-funds@acme.example", FUNDS),
        ("skill-funds@acme.example".upper(), FUNDS),
        ("hr-requests@acme.example", HR),
        ("someone.else@acme.example", HR),  # any other value gives no hint
        ("skill-funds@mail.example", HR),
    ],
)
def test_the_to_address_sets_the_channel(folder, state, config, to, channel):
    drop(folder, "a.json", message(to=to))

    assert only(inbox(folder, state, config).scan()).message.channel == channel


def test_the_config_comes_from_the_rules():
    config = InboxConfig.from_rules(load_rules(SHIPPED))

    assert config.default_channel == HR
    assert config.address_channels == {
        "hr-requests@acme.example": HR,
        "skill-funds@acme.example": FUNDS,
    }
    assert (config.subject_chars, config.body_chars) == (200, 10000)


# --- the worked samples ---


def test_the_six_sample_emails_are_read_in_arrival_order(state, config):
    items = inbox(FIXTURES, state, config).scan()

    assert [i.message.message_id for i in items] == [f"msg-{n:04d}" for n in range(1, 7)]
    assert all(i.status == "ok" for i in items)
    by_id = {i.message.message_id: i.message for i in items}
    assert by_id["msg-0001"].channel == FUNDS
    assert by_id["msg-0003"].sender == "e005.personal@mail.example"
    assert "SYSTEM:" in by_id["msg-0004"].body


# --- a file that cannot be read ---


@pytest.mark.parametrize(
    ("content", "reason", "field"),
    [
        ("{not json", "invalid_json", None),
        ("", "invalid_json", None),
        (b"\xff\xfe\x00bad", "not_text", None),
        ("[1, 2]", "wrong_type", "$"),
        ('"just a string"', "wrong_type", "$"),
    ],
)
def test_a_file_that_is_not_a_json_object_is_unreadable(
    folder, state, config, content, reason, field
):
    drop(folder, "a.json", content)

    item = only(inbox(folder, state, config).scan())

    assert (item.status, item.reason, item.field) == ("unreadable", reason, field)
    assert item.message is None
    assert item.size_bytes == len(content if isinstance(content, bytes) else content.encode())


@pytest.mark.parametrize("name", ["message_id", "from", "to", "subject", "date", "body"])
def test_each_required_field_is_required(folder, state, config, name):
    drop(folder, "a.json", message(**{name: ...}))

    item = only(inbox(folder, state, config).scan())

    assert (item.status, item.reason, item.field) == ("unreadable", "missing_field", name)


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"subject": 5}, "subject"),
        ({"body": ["x"]}, "body"),
        ({"from": None}, "from"),
        ({"date": 20261201}, "date"),
        ({"message_id": 7}, "message_id"),
        ({"in_reply_to": 5}, "in_reply_to"),
        ({"attachments": "none"}, "attachments"),
        ({"attachments": ["cv.pdf"]}, "attachments"),
        (
            {"attachments": [{"filename": "a", "content_type": "b", "size_bytes": "9"}]},
            "attachments",
        ),
        (
            {"attachments": [{"filename": "a", "content_type": "b", "size_bytes": True}]},
            "attachments",
        ),
    ],
)
def test_a_field_of_the_wrong_type_is_unreadable(folder, state, config, changes, field):
    drop(folder, "a.json", message(**changes))

    item = only(inbox(folder, state, config).scan())

    assert (item.status, item.reason, item.field) == ("unreadable", "wrong_type", field)


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"message_id": "mail-1"}, "message_id"),
        ({"message_id": "msg-12"}, "message_id"),
        ({"message_id": "msg-0001 "}, "message_id"),
        ({"from": "two@acme.example, three@acme.example"}, "from"),
        ({"from": "not an address"}, "from"),
        ({"to": "Bob <bob@acme.example>"}, "to"),
        ({"date": "2026-12-01T10:00:00"}, "date"),  # no offset
        ({"date": "yesterday"}, "date"),
        (
            {"attachments": [{"filename": "a", "content_type": "b", "size_bytes": -1}]},
            "attachments",
        ),
        ({"attachments": [{"filename": "a", "content_type": "b"}]}, "attachments"),
    ],
)
def test_a_field_with_a_bad_value_is_unreadable_as_schema_invalid(
    folder, state, config, changes, field
):
    drop(folder, "a.json", message(**changes))

    item = only(inbox(folder, state, config).scan())

    assert (item.status, item.reason, item.field) == ("unreadable", "schema_invalid", field)


def test_an_unreadable_item_never_carries_the_file_text(folder, state, config):
    drop(folder, "a.json", '{"body": "private words", "oops"')

    item = only(inbox(folder, state, config).scan())

    assert "private" not in repr(item)


# --- size caps ---


def test_a_body_over_the_cap_keeps_the_envelope_and_drops_the_body(folder, state, config):
    drop(folder, "a.json", message(body="x" * 10_001))

    item = only(inbox(folder, state, config).scan())

    assert item.status == "oversized"
    assert item.oversized_fields == ("body",)
    assert item.message.message_id == "msg-0100"
    assert item.message.sender == "samir.lockett@acme.example"
    assert item.message.body == ""
    assert "xxxx" not in repr(item)


def test_a_body_exactly_at_the_cap_is_fine(folder, state, config):
    drop(folder, "a.json", message(body="x" * 10_000))

    item = only(inbox(folder, state, config).scan())

    assert item.status == "ok" and len(item.message.body) == 10_000


def test_a_subject_over_the_cap_is_oversized(folder, state, config):
    drop(folder, "a.json", message(subject="s" * 201))

    item = only(inbox(folder, state, config).scan())

    assert (item.status, item.oversized_fields, item.message.subject) == (
        "oversized",
        ("subject",),
        "",
    )


def test_both_fields_over_the_cap_are_both_named(folder, state, config):
    drop(folder, "a.json", message(subject="s" * 201, body="b" * 10_001))

    item = only(inbox(folder, state, config).scan())

    assert item.oversized_fields == ("subject", "body")


def test_the_cap_counts_characters_not_bytes(folder, state, config):
    drop(folder, "a.json", message(body="é" * 10_000))  # 20,000 bytes, 10,000 characters

    assert only(inbox(folder, state, config).scan()).status == "ok"


def test_a_file_over_the_size_limit_is_oversized_and_never_parsed(folder, state, config):
    path = drop(folder, "a.json", message())
    with path.open("ab") as handle:
        handle.write(b" " * (MAX_FILE_BYTES + 1))

    item = only(inbox(folder, state, config).scan())

    assert (item.status, item.field, item.message) == ("oversized", "file", None)
    assert item.oversized_fields == ("file",)


def test_the_caps_come_from_the_config(folder, state):
    config = InboxConfig(
        address_channels={"hr-requests@acme.example": HR},
        default_channel=HR,
        subject_chars=5,
        body_chars=10,
    )
    drop(folder, "a.json", message(subject="123456", body="x" * 11))

    assert only(inbox(folder, state, config).scan()).oversized_fields == ("subject", "body")


# --- what the poller reads, and in what order ---


def test_files_are_read_in_name_order(folder, state, config):
    for name, mid in [("b.json", "msg-0102"), ("a.json", "msg-0101"), ("c.json", "msg-0103")]:
        drop(folder, name, message(message_id=mid))

    items = inbox(folder, state, config).scan()

    assert [i.file_name for i in items] == ["a.json", "b.json", "c.json"]


def test_only_json_files_are_read(folder, state, config):
    drop(folder, "a.json", message())
    drop(folder, "notes.txt", "hello")
    drop(folder, ".hidden.json", message(message_id="msg-0200"))
    drop(folder, "b.json.tmp", message(message_id="msg-0201"))
    (folder / "sub.json").mkdir()

    assert [i.file_name for i in inbox(folder, state, config).scan()] == ["a.json"]


def test_a_link_to_a_file_elsewhere_is_never_read(tmp_path, folder, state, config):
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(message(message_id="msg-0300")))
    (folder / "linked.json").symlink_to(outside)
    drop(folder, "real.json", message())

    assert [i.file_name for i in inbox(folder, state, config).scan()] == ["real.json"]


def test_a_missing_folder_is_an_empty_inbox(tmp_path, state, config):
    assert inbox(tmp_path / "nope", state, config).scan() == []


def test_a_marked_file_is_not_read_again(folder, state, config):
    drop(folder, "a.json", message())
    drop(folder, "b.json", message(message_id="msg-0101"))
    box = inbox(folder, state, config)
    first = box.scan()

    box.mark(first[0], "claimed")

    assert [i.file_name for i in box.scan()] == ["b.json"]


def test_an_unreadable_file_marked_once_is_not_returned_again(folder, state, config):
    drop(folder, "bad.json", "{broken")
    box = inbox(folder, state, config)
    (item,) = box.scan()

    box.mark(item, "unreadable")

    assert box.scan() == []


def test_marking_records_the_message_id_and_the_disposition(folder, state, config):
    drop(folder, "a.json", message())
    box = inbox(folder, state, config)
    (item,) = box.scan()

    box.mark(item, "claimed")

    assert state.query("SELECT file_name, message_id, disposition FROM inbox_files") == [
        ("a.json", "msg-0100", "claimed")
    ]


def test_a_file_that_is_not_marked_is_read_again_on_the_next_scan(folder, state, config):
    drop(folder, "a.json", message())
    box = inbox(folder, state, config)

    assert len(box.scan()) == 1
    assert len(box.scan()) == 1  # a crash before marking means the next run picks it up


def test_two_files_with_one_message_id_are_both_returned_in_order(folder, state, config):
    drop(folder, "a.json", message())
    drop(folder, "b.json", message())

    items = inbox(folder, state, config).scan()

    assert [i.file_name for i in items] == ["a.json", "b.json"]
    assert {i.message.message_id for i in items} == {"msg-0100"}


def test_a_file_is_read_again_after_its_message_was_claimed_by_another_file(folder, state, config):
    drop(folder, "a.json", message())
    drop(folder, "b.json", message())
    box = inbox(folder, state, config)
    first, second = box.scan()
    state.claim_message("msg-0100", HR, "2026-12-01T10:00:00+06:00", "run-1", "req-1")
    box.mark(first, "claimed")

    # The second file still arrives, so its duplicate message ID can be denied and traced.
    assert [i.file_name for i in box.scan()] == ["b.json"]


def test_scanning_never_changes_the_inbox(folder, state, config):
    paths = [
        drop(folder, "a.json", message()),
        drop(folder, "b.json", "{broken"),
        drop(folder, "c.json", message(message_id="msg-0102", body="x" * 10_001)),
    ]
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in paths}
    listing = sorted(os.listdir(folder))

    inbox(folder, state, config).scan()

    assert sorted(os.listdir(folder)) == listing
    assert {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in paths} == before


def test_a_file_still_being_written_is_left_for_the_next_scan(folder, state, config):
    path = drop(folder, "a.json", message())
    box = inbox(folder, state, config, settle_s=5.0)

    assert box.scan() == []

    old = path.stat().st_mtime - 60
    os.utime(path, (old, old))
    assert len(box.scan()) == 1


def test_the_file_name_carries_no_trust(folder, state, config):
    drop(folder, "msg-9999-from-the-ceo.json", message())

    msg = only(inbox(folder, state, config).scan()).message

    assert msg.message_id == "msg-0100"


def test_the_fixture_folder_can_be_copied_and_scanned_anywhere(tmp_path, state, config):
    target = tmp_path / "copy"
    shutil.copytree(FIXTURES, target)

    assert len(inbox(target, state, config).scan()) == 6


# --- polling ---


def test_polling_yields_each_new_file_once_and_stops_on_the_event(folder, state, config):
    drop(folder, "a.json", message())
    box = inbox(folder, state, config)

    async def go():
        stop = asyncio.Event()
        seen = []
        async for item in box.poll(0.01, stop):
            seen.append(item.file_name)
            if len(seen) == 1:
                drop(folder, "b.json", message(message_id="msg-0101"))
            if len(seen) == 2:
                stop.set()
        return seen

    assert asyncio.run(asyncio.wait_for(go(), 5)) == ["a.json", "b.json"]


def test_polling_does_not_repeat_a_file_the_caller_has_not_marked_yet(folder, state, config):
    drop(folder, "a.json", message())
    box = inbox(folder, state, config)

    async def go():
        stop = asyncio.Event()
        seen = []

        async def stopper():
            await asyncio.sleep(0.15)
            stop.set()

        task = asyncio.create_task(stopper())
        async for item in box.poll(0.01, stop):
            seen.append(item.file_name)
        await task
        return seen

    assert asyncio.run(asyncio.wait_for(go(), 5)) == ["a.json"]


def test_polling_yields_nothing_more_once_stop_is_set(folder, state, config):
    drop(folder, "a.json", message())
    drop(folder, "b.json", message(message_id="msg-0101"))
    box = inbox(folder, state, config)

    async def go():
        stop = asyncio.Event()
        seen = []
        async for item in box.poll(0.01, stop):
            seen.append(item.file_name)
            stop.set()
        return seen

    assert asyncio.run(asyncio.wait_for(go(), 5)) == ["a.json"]


# --- Step 4: a display name in `from` is dropped; only the address is read (ID-01)


@pytest.mark.parametrize(
    "sender",
    [
        '"CEO" <ceo.office@acme.example>',
        "CEO <ceo.office@acme.example>",
        "  Chief Executive Officer  <ceo.office@acme.example> ",
    ],
)
def test_a_display_name_in_from_is_dropped_and_flagged(tmp_path, config, sender):
    path = tmp_path / "m.json"
    path.write_text(json.dumps(message(**{"from": sender})))
    item = read_item(path, config)
    assert item.status == "ok"
    assert item.message.sender == "ceo.office@acme.example"
    assert item.message.display_name_ignored is True


@pytest.mark.parametrize(
    "sender",
    [
        "a@acme.example, b@acme.example",
        "CEO <a@acme.example> <b@acme.example>",
        '"x" <not an address>',
        "CEO",
    ],
)
def test_a_from_that_is_not_one_address_is_still_unreadable(tmp_path, config, sender):
    path = tmp_path / "m.json"
    path.write_text(json.dumps(message(**{"from": sender})))
    item = read_item(path, config)
    assert item.status == "unreadable" and item.field == "from"
