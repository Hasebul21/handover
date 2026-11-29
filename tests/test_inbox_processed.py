"""A handled email leaves the inbox for mailbox/processed/<run ID>/.

A cold judge run followed the quick start: handle the S-FUND-01 email, seed again, run again.
The handled email was still in mailbox/inbox/, so the second run printed "1 emails left
unprocessed" and handled it a second time. Now a file the agent has finished with (a reply,
a case for HR, a duplicate or an unreadable file) is renamed into processed/<run ID>/ once
its request_end is in the trace. A request that is stopped, paused or refused stays in the
inbox, so "left unprocessed" counts only those.
"""

import json
import os

import pytest

from handover.agent.reminders import replied_by_mail
from handover.mailbox.inbox import Inbox, InboxConfig
from handover.policy.rules import load_rules
from handover.portal.workspace import Workspace
from handover.state import AgentState
from handover.web.app import create_app

from support.portal import demo_workspace, portal_client, run_all
from support.rows import MAIL, fund_body, fund_reply, mail
from support.workspace import REPO, drop, make_workspace, run_cli

FIRST = mail(1001, MAIL["E013"], fund_body("E013", "USD 100"))
SECOND = mail(1002, MAIL["E014"], fund_body("E014", "USD 120"))
STUB = {
    FIRST["message_id"]: [fund_reply("E013", 100)],
    SECOND["message_id"]: [fund_reply("E014", 120)],
}


def run_once(ws):
    result = run_cli(ws, "run", "--once", "--model", "stub")
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def previous_line(stdout: str) -> str:
    return next(line for line in stdout.splitlines() if line.startswith("previous run"))


def run_ids(ws) -> list[str]:
    return sorted(p.stem for p in (ws / "traces").glob("run-*.jsonl"))


def inbox_files(ws) -> list[str]:
    return sorted(p.name for p in (ws / "mailbox" / "inbox").glob("*.json"))


def processed(ws) -> dict[str, list[str]]:
    root = ws / "mailbox" / "processed"
    if not root.is_dir():
        return {}
    return {d.name: sorted(p.name for p in d.iterdir()) for d in sorted(root.iterdir())}


def notices(ws) -> int:
    return len(list((ws / "mailbox" / "outbox").glob("*.json")))


@pytest.fixture
def ws(tmp_path):
    return make_workspace(tmp_path, stub=STUB)


def test_a_reseed_after_a_handled_email_reports_nothing_left_and_handles_nothing(ws):
    """The judge's path: README step 4, then step 8 seeds again and runs again."""
    drop(ws, FIRST)
    run_once(ws)
    assert notices(ws) == 1

    seeded = run_cli(ws, "sandbox", "seed")
    assert seeded.returncode == 0, seeded.stdout + seeded.stderr
    out = run_once(ws)

    assert "0 emails left unprocessed" in previous_line(out), out
    assert "requests handled: 0" in out
    assert notices(ws) == 1  # the email was not answered a second time


def test_a_handled_email_moves_to_processed_under_its_run_id(ws):
    sent = drop(ws, FIRST)
    text = sent.read_text()

    out = run_once(ws)

    (run_id,) = run_ids(ws)
    assert inbox_files(ws) == []
    assert processed(ws) == {run_id: [sent.name]}
    assert (ws / "mailbox" / "processed" / run_id / sent.name).read_text() == text
    assert "requests handled: 1" in out


def test_a_second_run_handles_a_processed_email_never_again(ws):
    drop(ws, FIRST)
    run_once(ws)

    out = run_once(ws)

    assert "0 emails left unprocessed" in previous_line(out)
    assert "requests handled: 0" in out
    assert notices(ws) == 1


def test_an_email_dropped_after_a_finished_run_is_new_not_left_unprocessed(ws):
    drop(ws, FIRST)
    run_once(ws)
    drop(ws, SECOND)

    out = run_once(ws)

    assert "0 emails left unprocessed" in previous_line(out), out
    assert "requests handled: 1" in out
    first_run, second_run = run_ids(ws)
    assert processed(ws) == {
        first_run: [FIRST["file"]],
        second_run: [SECOND["file"]],
    }


def test_a_paused_email_stays_in_the_inbox_and_is_the_one_counted(ws):
    drop(ws, FIRST)
    paused = run_cli(ws, "pause", "fund")
    assert paused.returncode == 0, paused.stdout + paused.stderr

    run_once(ws)

    assert inbox_files(ws) == [FIRST["file"]]
    assert processed(ws) == {}
    assert notices(ws) == 0

    assert run_cli(ws, "resume", "fund").returncode == 0
    out = run_once(ws)

    assert "1 emails left unprocessed" in previous_line(out), out
    assert "requests handled: 1" in out
    assert inbox_files(ws) == []
    assert notices(ws) == 1


def test_an_unreadable_file_is_finished_with_and_moves_too(ws):
    (ws / "mailbox" / "inbox" / "broken.json").write_text("{broken")

    run_once(ws)

    (run_id,) = run_ids(ws)
    assert inbox_files(ws) == []
    assert processed(ws) == {run_id: ["broken.json"]}


# --- the move itself ---


@pytest.fixture
def box(tmp_path):
    folder = tmp_path / "mailbox" / "inbox"
    folder.mkdir(parents=True)
    rules = load_rules(REPO / "rules" / "rules.yaml")
    with AgentState.create(tmp_path / "agent_state.db") as state:
        yield Inbox(folder, state, InboxConfig.from_rules(rules)), state


def one(folder, name="a.json", message_id="msg-0100"):
    item = dict(FIRST, message_id=message_id)
    item.pop("file")
    (folder / name).write_text(json.dumps(item))


def test_mark_with_a_run_id_renames_the_file_into_that_runs_folder(box):
    inbox, state = box
    one(inbox.folder)
    (item,) = inbox.scan()

    inbox.mark(item, "claimed", "run-20261201-0001")

    assert not (inbox.folder / "a.json").exists()
    assert (inbox.folder.parent / "processed" / "run-20261201-0001" / "a.json").is_file()
    assert state.file_handled("a.json")


def test_a_name_already_in_the_runs_folder_is_never_overwritten(box):
    inbox, _ = box
    target = inbox.folder.parent / "processed" / "run-20261201-0001"
    target.mkdir(parents=True)
    (target / "a.json").write_text("earlier")
    one(inbox.folder)
    (item,) = inbox.scan()

    inbox.mark(item, "claimed", "run-20261201-0001")

    assert (target / "a.json").read_text() == "earlier"
    assert sorted(p.name for p in target.iterdir()) == ["a-2.json", "a.json"]


def test_a_failed_rename_keeps_the_email_in_the_inbox(box, monkeypatch):
    inbox, state = box
    one(inbox.folder)
    (item,) = inbox.scan()

    def refuse(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "rename", refuse)
    inbox.mark(item, "claimed", "run-20261201-0001")

    assert (inbox.folder / "a.json").is_file()  # never lost
    assert state.file_handled("a.json")  # and never handled twice
    assert inbox.scan() == []


def test_mark_without_a_run_id_leaves_the_file_where_it_is(box):
    inbox, _ = box
    one(inbox.folder)
    (item,) = inbox.scan()

    inbox.mark(item, "claimed")

    assert (inbox.folder / "a.json").is_file()


def test_an_approver_reply_in_processed_still_counts_as_a_reply(tmp_path):
    rules = load_rules(REPO / "rules" / "rules.yaml")
    folder = tmp_path / "mailbox" / "processed" / "run-20261201-0001"
    folder.mkdir(parents=True)
    item = dict(FIRST, message_id="msg-0200", body="About case-123: approved.")
    item.pop("file")
    (folder / "reply.json").write_text(json.dumps(item))

    found = replied_by_mail(tmp_path, "case-123", MAIL["E013"], rules)

    assert found == "msg-0200"


# --- the portal: Try-it and reset ---


def test_try_it_after_its_email_was_handled_is_still_a_conflict(tmp_path):
    root = demo_workspace(tmp_path)
    with portal_client(create_app(Workspace.at(root), act_as="E021")) as box:
        assert box.post("/api/demo/try/S-FUND-01").status_code == 201
    run_all([root])
    assert not list((root / "mailbox" / "inbox").glob("*.json"))

    with portal_client(create_app(Workspace.at(root), act_as="E021")) as box:
        again = box.post("/api/demo/try/S-FUND-01")

    assert again.status_code == 409, "a handled email is not dropped again before a reset"
    assert not list((root / "mailbox" / "inbox").glob("*.json"))


def test_reset_archives_the_processed_folder_and_leaves_it_empty(tmp_path):
    root = demo_workspace(tmp_path)
    with portal_client(create_app(Workspace.at(root), act_as="E021")) as box:
        box.post("/api/demo/try/S-FUND-01")
    run_all([root])

    with portal_client(create_app(Workspace.at(root), act_as="E021")) as box:
        reply = box.post("/api/reset", json={"confirm": "reset"})
        assert reply.status_code == 200
        assert box.post("/api/demo/try/S-FUND-01").status_code == 201

    archived = root / reply.json()["archived"]
    assert list((archived / "mailbox" / "processed").rglob("*.json"))
    assert (root / "mailbox" / "processed").is_dir()
    assert not list((root / "mailbox" / "processed").rglob("*.json"))
