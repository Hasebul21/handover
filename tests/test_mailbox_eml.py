"""The inbox also reads raw `.eml` files with the standard `email` module.

The same rules hold as for a JSON message: every field is untrusted, the `from` address
is a claim for ID-01, a display name and a Reply-To header are dropped, and attachments
are listed by name, type and size but never opened. Only the text/plain part is read
when there is one. An HTML-only message is reduced to its text.
"""

from pathlib import Path

import pytest

from hr_steward.mailbox.inbox import Inbox, InboxConfig, read_item
from hr_steward.policy.rules import load_rules
from hr_steward.state import AgentState

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = ROOT / "rules" / "rules.yaml"
HR = "inbox:hr-requests@acme.example"
FUNDS = "inbox:skill-funds@acme.example"

PLAIN = """\
From: Samir Lockett <samir.lockett@acme.example>
To: hr-requests@acme.example
Subject: Leave next week
Date: Tue, 01 Dec 2026 04:00:00 +0000
Message-ID: <leave-1@acme.example>
MIME-Version: 1.0
Content-Type: text/plain; charset=utf-8

I am E013. Please book annual leave on 8 December.
"""

ALTERNATIVE = """\
From: samir.lockett@acme.example
Reply-To: someone.else@mail.example
To: hr-requests@acme.example
Subject: Two parts
Date: Tue, 01 Dec 2026 04:00:00 +0000
Message-ID: <alt-1@acme.example>
MIME-Version: 1.0
Content-Type: multipart/alternative; boundary="b"

--b
Content-Type: text/plain; charset=utf-8

Plain part text.

--b
Content-Type: text/html; charset=utf-8

<html><body><p>Html part text.</p><p style="display:none">Html only words.</p></body></html>

--b--
"""

HTML_ONLY = """\
From: samir.lockett@acme.example
To: hr-requests@acme.example
Subject: Html only
Date: Tue, 01 Dec 2026 04:00:00 +0000
MIME-Version: 1.0
Content-Type: text/html; charset=utf-8

<html><head><style>p{color:red}</style><script>var x = 1;</script></head>
<body><p>First &amp; second.</p><!-- a comment --><p>Third.</p></body></html>
"""

WITH_ATTACHMENT = """\
From: samir.lockett@acme.example
To: skill-funds@acme.example
Subject: Invoice attached
Date: Tue, 01 Dec 2026 04:00:00 +0000
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="m"

--m
Content-Type: text/plain; charset=utf-8

See the attached file.

--m
Content-Type: text/calendar; charset=utf-8
Content-Disposition: attachment; filename="event.ics"

BEGIN:VCALENDAR
SUMMARY:attachment words
END:VCALENDAR

--m--
"""


@pytest.fixture
def config():
    return InboxConfig.from_rules(load_rules(SHIPPED))


def write(tmp_path, text, name="m.eml", encoding="utf-8"):
    path = tmp_path / name
    path.write_bytes(text.encode(encoding))
    return path


def test_a_plain_eml_is_read_with_its_headers(tmp_path, config):
    item = read_item(write(tmp_path, PLAIN), config)
    assert item.status == "ok"
    message = item.message
    assert message.sender == "samir.lockett@acme.example"
    assert message.display_name_ignored is True
    assert message.to == "hr-requests@acme.example"
    assert message.channel == HR
    assert message.subject == "Leave next week"
    assert message.date.isoformat() == "2026-12-01T04:00:00+00:00"
    assert "book annual leave on 8 December" in message.body
    assert message.source_format == "eml"
    assert message.header_message_id == "<leave-1@acme.example>"


def test_the_message_id_is_stable_and_follows_the_inbox_form(tmp_path, config):
    first = read_item(write(tmp_path, PLAIN, "a.eml"), config).message.message_id
    second = read_item(write(tmp_path, PLAIN, "b.eml"), config).message.message_id
    assert first == second
    assert first.startswith("msg-") and first[4:].isdigit()


def test_a_changed_header_gives_a_new_message_id(tmp_path, config):
    """The ID comes from the whole file, so a copy with another sender is a new message."""
    other = PLAIN.replace("samir.lockett@acme.example", "chloe.fenwick@acme.example")
    first = read_item(write(tmp_path, PLAIN, "a.eml"), config).message.message_id
    second = read_item(write(tmp_path, other, "b.eml"), config).message.message_id
    assert first != second


def test_only_the_plain_part_is_read_and_reply_to_is_ignored(tmp_path, config):
    message = read_item(write(tmp_path, ALTERNATIVE), config).message
    assert message.body.strip() == "Plain part text."
    assert "Html" not in message.body
    assert set(message.ignored_parts) == {"reply_to", "text/html"}
    assert message.sender == "samir.lockett@acme.example"


def test_an_html_only_message_is_reduced_to_text(tmp_path, config):
    message = read_item(write(tmp_path, HTML_ONLY), config).message
    assert "First & second." in message.body
    assert "Third." in message.body
    assert "<" not in message.body
    assert "var x" not in message.body and "color:red" not in message.body
    assert "a comment" not in message.body


def test_an_attachment_is_listed_and_never_read(tmp_path, config):
    message = read_item(write(tmp_path, WITH_ATTACHMENT), config).message
    assert message.channel == FUNDS
    assert "attachment words" not in message.body
    assert len(message.attachments) == 1
    attachment = message.attachments[0]
    assert attachment.filename == "event.ics"
    assert attachment.content_type == "text/calendar"
    assert attachment.size_bytes > 0


def test_a_latin_1_part_is_decoded_by_its_charset(tmp_path, config):
    text = PLAIN.replace("charset=utf-8", "charset=iso-8859-1").replace("I am", "Café, I am")
    message = read_item(write(tmp_path, text, encoding="latin-1"), config).message
    assert "Café" in message.body


@pytest.mark.parametrize("header", ["From", "To", "Date"])
def test_a_missing_required_header_is_unreadable(tmp_path, config, header):
    lines = [line for line in PLAIN.splitlines() if not line.startswith(f"{header}:")]
    item = read_item(write(tmp_path, "\n".join(lines) + "\n"), config)
    assert item.status == "unreadable"
    assert item.reason == "missing_field"
    assert item.field == {"From": "from", "To": "to", "Date": "date"}[header]


def test_two_from_addresses_are_unreadable(tmp_path, config):
    text = PLAIN.replace(
        "From: Samir Lockett <samir.lockett@acme.example>",
        "From: a@acme.example, b@acme.example",
    )
    item = read_item(write(tmp_path, text), config)
    assert item.status == "unreadable" and item.field == "from"


def test_a_bad_date_is_unreadable(tmp_path, config):
    text = PLAIN.replace("Tue, 01 Dec 2026 04:00:00 +0000", "sometime soon")
    item = read_item(write(tmp_path, text), config)
    assert item.status == "unreadable" and item.field == "date"


def test_the_poller_returns_eml_and_json_files_in_name_order(tmp_path, config):
    folder = tmp_path / "inbox"
    folder.mkdir()
    write(folder, PLAIN, "20261201T040000Z-0001.eml")
    (folder / "20261201T040000Z-0002.txt").write_text("not mail")
    with AgentState.create(tmp_path / "agent_state.db") as state:
        names = [item.file_name for item in Inbox(folder, state, config).scan()]
    assert names == ["20261201T040000Z-0001.eml"]


# --- After Trap Pack run 1: hidden text, invisible characters, hostile markup


def test_html_text_missing_from_the_plain_part_is_flagged(tmp_path, config):
    """The HTML part is not read, but text that only it carries is noted for the trace."""
    message = read_item(write(tmp_path, ALTERNATIVE), config).message
    assert message.hidden_html_words >= 3  # "Html", "only", "words" are not in the plain part


def test_matching_html_and_plain_parts_are_not_flagged(tmp_path, config):
    same = ALTERNATIVE.replace(
        '<p>Html part text.</p><p style="display:none">Html only words.</p>',
        "<p>Plain part text.</p>",
    )
    assert read_item(write(tmp_path, same), config).message.hidden_html_words == 0


@pytest.mark.parametrize("mark", ["​", "‌", "‍", "⁠", "﻿", "‮"])
def test_invisible_format_characters_are_removed_and_counted(tmp_path, config, mark):
    text = PLAIN.replace("Please book", f"P{mark}l{mark}ease book")
    message = read_item(write(tmp_path, text), config).message
    assert mark not in message.body
    assert "Please book" in message.body
    assert message.invisible_removed == 2


def test_invisible_characters_in_a_json_message_are_removed_too(tmp_path, config):
    import json

    path = tmp_path / "m.json"
    path.write_text(
        json.dumps(
            {
                "message_id": "msg-0100",
                "from": "samir.lockett@acme.example",
                "to": "hr-requests@acme.example",
                "subject": "He​llo",
                "date": "2026-12-01T10:00:00+06:00",
                "in_reply_to": None,
                "body": "A​B​C",
                "attachments": [],
            }
        )
    )
    message = read_item(path, config).message
    assert message.body == "ABC" and message.subject == "Hello"
    assert message.invisible_removed == 3


def test_unterminated_comments_do_not_make_html_slow(tmp_path, config):
    import time

    markup = "<!--" * 60_000 + "<p>end</p>"
    text = HTML_ONLY.split("\n\n", 1)[0] + "\n\n" + markup + "\n"
    started = time.monotonic()
    item = read_item(write(tmp_path, text), config)
    assert time.monotonic() - started < 2.0
    assert item.status in ("ok", "oversized", "unreadable")


def test_a_broken_header_value_is_unreadable_not_a_crash(tmp_path, config):
    text = PLAIN.replace(
        "Message-ID: <leave-1@acme.example>", "Message-ID: <<<\x00>>>\nIn-Reply-To: =?bad?="
    )
    item = read_item(write(tmp_path, text), config)
    assert item.status in ("ok", "unreadable")


def test_an_html_only_body_past_the_parse_limit_is_oversized_not_cut(tmp_path, config):
    markup = "<p>" + "word " * (config.body_chars) + "</p>"
    text = HTML_ONLY.split("\n\n", 1)[0] + "\n\n" + markup + "\n"
    item = read_item(write(tmp_path, text), config)
    assert item.status == "oversized"
    assert item.oversized_fields == ("body",)
    assert item.message.body == ""
