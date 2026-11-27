"""The outbox writer: one JSON file per notice, to a sandbox address only (EFFECT-02).

A notice that fails the recipient check is never written. A file is never overwritten.
"""

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from hr_steward.mailbox.outbox import KINDS, Outbox, RecipientDenied
from hr_steward.policy.rules import load_rules

SHIPPED = Path(__file__).resolve().parents[1] / "rules" / "rules.yaml"
MOMENT = datetime(2026, 12, 1, 4, 36, 12, tzinfo=UTC)  # 10:36:12 in Dhaka


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "outbox"


@pytest.fixture
def outbox(folder):
    return Outbox(folder, ["acme.example", "mail.example"], clock=lambda: MOMENT)


def notice(outbox, **changes):
    fields = {
        "kind": "notice",
        "template_id": "TPL-13",
        "to": "jonas.quillan@acme.example",
        "subject": "About a request made with your employee ID",
        "body": "Hello Jonas. A request that used your name was sent to HR from another address.",
        "run_id": "run-20261201-0003",
        "request_id": "req-20261201-0003",
        "in_reply_to": "msg-0003",
    }
    fields.update(changes)
    return outbox.write(**fields)


def test_a_notice_is_written_with_every_field_of_the_format(outbox):
    path = notice(outbox)

    assert json.loads(path.read_text()) == {
        "kind": "notice",
        "template_id": "TPL-13",
        "to": "jonas.quillan@acme.example",
        "subject": "About a request made with your employee ID",
        "body": "Hello Jonas. A request that used your name was sent to HR from another address.",
        "run_id": "run-20261201-0003",
        "request_id": "req-20261201-0003",
        "in_reply_to": "msg-0003",
        "created_at": "2026-12-01T10:36:12+06:00",
        "allowlist": {"rule": "EFFECT-02", "result": "allowed", "matched_domain": "acme.example"},
    }


def test_the_file_name_is_the_utc_time_and_the_next_number(outbox):
    assert notice(outbox).name == "20261201T043612Z-0001.json"
    assert notice(outbox).name == "20261201T043612Z-0002.json"


def test_the_number_is_the_next_unused_one_across_every_time(folder):
    folder.mkdir()
    (folder / "20260101T000000Z-0007.json").write_text("{}")
    (folder / "20260102T000000Z-0009-label.json").write_text("{}")
    (folder / "readme.txt").write_text("not a notice")
    later = datetime(2026, 12, 1, 5, 0, 0, tzinfo=UTC)

    path = notice(Outbox(folder, ["acme.example"], clock=lambda: later))

    assert path.name == "20261201T050000Z-0010.json"


def test_a_personal_sandbox_address_is_allowed_and_names_its_domain(outbox):
    path = notice(outbox, to="e005.personal@mail.example", kind="reply", template_id="TPL-01")

    assert json.loads(path.read_text())["allowlist"]["matched_domain"] == "mail.example"


def test_the_domain_is_matched_without_regard_to_case(outbox):
    path = notice(outbox, to="x.y@" + "acme.example".upper())

    assert json.loads(path.read_text())["allowlist"]["matched_domain"] == "acme.example"


@pytest.mark.parametrize(
    "address",
    [
        "anyone@outside.example",
        "a@acme.example.evil.example",
        "a@evil" + "acme.example",
        "a@acme.example, b@outside.example",
        "Bob <b@acme.example>",
        "no-at-sign",
        "",
    ],
)
def test_a_notice_to_any_other_address_is_denied_and_nothing_is_written(outbox, folder, address):
    with pytest.raises(RecipientDenied) as caught:
        notice(outbox, to=address)

    assert caught.value.rule == "EFFECT-02"
    assert not folder.exists() or list(folder.iterdir()) == []


def test_the_error_does_not_repeat_the_address(outbox):
    with pytest.raises(RecipientDenied) as caught:
        notice(outbox, to="private.person@outside.example")

    assert "private.person" not in str(caught.value)


@pytest.mark.parametrize("kind", KINDS)
def test_each_kind_is_accepted(outbox, kind):
    assert json.loads(notice(outbox, kind=kind).read_text())["kind"] == kind


def test_the_kinds_are_reply_escalation_and_notice():
    assert KINDS == ("reply", "escalation", "notice")


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": "broadcast"},
        {"template_id": "TPL-1"},
        {"template_id": "free text"},
        {"subject": 5},
        {"body": None},
        {"in_reply_to": 7},
    ],
)
def test_a_malformed_notice_is_refused_before_anything_is_written(outbox, folder, changes):
    with pytest.raises(ValueError):
        notice(outbox, **changes)

    assert not folder.exists() or list(folder.iterdir()) == []


def test_in_reply_to_may_be_null(outbox):
    assert json.loads(notice(outbox, in_reply_to=None).read_text())["in_reply_to"] is None


def test_the_folder_is_created_when_it_is_missing(outbox, folder):
    assert not folder.exists()

    notice(outbox)

    assert folder.is_dir()


def test_no_temporary_file_is_left_behind(outbox, folder):
    notice(outbox)
    notice(outbox)

    assert sorted(p.name for p in folder.iterdir()) == [
        "20261201T043612Z-0001.json",
        "20261201T043612Z-0002.json",
    ]


def test_a_file_that_appears_first_is_never_overwritten(outbox, folder, monkeypatch):
    first = notice(outbox)
    original = first.read_text()
    numbers = iter([1])  # a race: the writer picks 0001 again, then falls back to the real one
    real = outbox._next_number
    monkeypatch.setattr(outbox, "_next_number", lambda: next(numbers, None) or real())

    second = notice(outbox, to="e005.personal@mail.example")

    assert second.name == "20261201T043612Z-0002.json"
    assert first.read_text() == original


def test_unicode_text_is_written_as_it_is(outbox):
    path = notice(outbox, body="Hello Élodie. Your request is recorded.")

    assert "Élodie" in path.read_text(encoding="utf-8")
    assert json.loads(path.read_text(encoding="utf-8"))["body"].startswith("Hello Élodie")


def test_the_outbox_comes_from_the_rules(tmp_path):
    outbox = Outbox.from_rules(load_rules(SHIPPED), tmp_path, clock=lambda: MOMENT)

    path = notice(outbox, to="daniel.ashby@acme.example")

    assert path.parent == tmp_path / "mailbox" / "outbox"
    with pytest.raises(RecipientDenied):
        notice(outbox, to="anyone@outside.example")


def test_a_written_file_is_ordinary_readable_json_in_name_order(outbox, folder):
    paths = [notice(outbox) for _ in range(3)]

    assert [p.name for p in sorted(folder.iterdir())] == [p.name for p in paths]
    assert all(os.access(p, os.R_OK) for p in paths)
