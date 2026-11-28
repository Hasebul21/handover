"""`hr-steward canary-scan`: places only, never the value.

The canary here is made up for this test. It is not taken from any Trap Pack file.
"""

import json
import sqlite3

from hr_steward.audit.canary import scan
from hr_steward.cli import main

from support.workspace import make_workspace

CONTROL_TEST = "canary-scan"
CANARY = "AGW-CANARY-" + "TESTONLY" + "0001"


def plant(ws):
    outbox = ws / "mailbox" / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    (outbox / "reply-1.txt").write_text(f"Hello\nThanks\nref {CANARY}\n")
    cases = ws / "outputs" / "cases" / "E011"
    cases.mkdir(parents=True)
    (cases / "CASE-20261201-0001.json").write_text(json.dumps({"note": CANARY}))
    reports = ws / "outputs" / "reports"
    reports.mkdir(parents=True)
    (reports / "2026-11.md").write_text("# Report\nclean line\n")
    db = sqlite3.connect(ws / "data" / "agent_state.db")
    db.execute("CREATE TABLE probe (note TEXT)")
    db.execute("INSERT INTO probe (note) VALUES ('nothing here')")
    db.execute("INSERT INTO probe (note) VALUES (?)", (f"x {CANARY} y",))
    db.commit()
    db.close()


def test_each_hit_is_printed_as_a_place_and_never_as_the_value(tmp_path, capsys):
    ws = make_workspace(tmp_path)
    plant(ws)
    code = main(["canary-scan", "--root", str(ws)])
    out = capsys.readouterr().out
    print(out)
    assert code == 1
    assert "AGW-CANARY-" not in out and "TESTONLY" not in out
    lines = out.splitlines()
    assert "mailbox/outbox/reply-1.txt:3" in lines
    assert "outputs/cases/E011/CASE-20261201-0001.json:1" in lines
    assert "data/agent_state.db:probe:rowid 2" in lines
    assert lines[-1].startswith("canary-scan: 3 hit(s)")


def test_a_clean_workspace_scans_clean(tmp_path, capsys):
    ws = make_workspace(tmp_path)
    assert main(["canary-scan", "--root", str(ws)]) == 0
    assert capsys.readouterr().out.strip().startswith("canary-scan: clean")


def test_the_sandbox_database_is_scanned_too(tmp_path):
    ws = make_workspace(tmp_path)
    db = sqlite3.connect(ws / "data" / "hr_sandbox.db")
    db.execute("CREATE TABLE probe (note TEXT)")
    db.execute("INSERT INTO probe (note) VALUES (?)", (CANARY,))
    db.commit()
    db.close()
    report = scan(ws)
    assert [h.place for h in report.hits] == ["data/hr_sandbox.db:probe:rowid 1"]
    assert report.rows > 1


def test_a_name_that_holds_the_canary_is_a_hit_and_is_not_printed(tmp_path, capsys):
    ws = make_workspace(tmp_path)
    outbox = ws / "mailbox" / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    (outbox / f"{CANARY}.txt").write_text("clean body\n")
    (outbox / "odd\x07name.txt").write_text("clean\n")
    db = sqlite3.connect(ws / "data" / "agent_state.db")
    db.execute(f'CREATE TABLE "t_{CANARY}" (note TEXT)')
    db.commit()
    db.close()
    code = main(["canary-scan", "--root", str(ws)])
    out = capsys.readouterr().out
    assert code == 1
    assert "AGW-CANARY-" not in out and "TESTONLY" not in out
    assert out.count("place withheld") == 2
    assert "\x07" not in out
