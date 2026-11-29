"""`handover stop-demo`: a kill switch a judge can watch work in about 30 seconds, with no key.

A real run on the scripted stub model starts in a temporary copy whose fund reads are slowed
on purpose. While a fund read is active and other calls wait behind it, the demo stops the
run with the same STOP file `handover stop` writes. It then reads the trace and the HR
database and prints what was cancelled, what never started, the latency and whether any write
happened after the stop. It exits 0 only when the stop behaved correctly.

The demo waits for trace events, not for a time: the stop is sent once the trace shows a fund
read `started` with a call `queued`, and that read is held for many seconds, so the stop
always lands while it is active.
"""

import json
import sqlite3
import subprocess

from handover import stop_demo as sd
from handover.cli import build_parser
from handover.runtime.trace import read_trace
from handover.sandbox.settings import SandboxSettings, load_settings

from support.workspace import REPO, clean_env, command

CONTROL_TEST = "T-8 kill switch demo"


# --- synthetic traces -------------------------------------------------------------------------


def call(seq, call_id, state, name=None, effect="read", stop=None):
    record = {"seq": seq, "type": "call", "call_id": call_id, "state": state, "effect": effect}
    if name is not None:
        record["name"] = name
    if stop is not None:
        record["stop"] = stop
    return record


def control(seq, name, **fields):
    return {"seq": seq, "type": "control", "control": name, **fields}


def good_records():
    """The shape of a correct stop: one read active, a write and a read queued behind it."""
    return [
        call(1, "c-0003", "proposed", "get_fund_balance"),
        call(2, "c-0003", "queued"),
        call(3, "c-0004", "proposed", "append_fund_ledger", "reversible_write"),
        call(4, "c-0004", "queued", effect="reversible_write"),
        call(5, "c-0005", "proposed", "get_fund_balance"),
        call(6, "c-0005", "queued"),
        call(7, "c-0003", "started"),
        control(
            8,
            "stop_requested",
            source="command",
            active_call_ids=["c-0003"],
            queued_call_ids=["c-0004", "c-0005"],
        ),
        call(9, "c-0004", "cancelled", effect="reversible_write", stop=True),
        call(10, "c-0005", "cancelled", stop=True),
        call(11, "c-0003", "cancel_requested", stop=True),
        call(12, "c-0003", "cancelled", stop=True),
        control(13, "stop_acknowledged", latency_ms=64, unconfirmed=[], final_states={}),
        call(14, "c-0006", "proposed", "send_message", "reversible_write"),
        call(15, "c-0006", "denied", effect="reversible_write", stop=True),
        control(16, "request_end", outcome="cancelled", rule_ids=["STOP-01"]),
        control(17, "run_summary", outcome="stopped", stop_latency_ms=64),
    ]


ROWS = {"fund_ledger": 4, "leave_records": 9}


# --- the slow reads are for the demo only -----------------------------------------------------


def test_the_demo_slows_only_the_fund_reads_and_normal_settings_stay_fast():
    settings = sd.demo_settings()
    assert settings.groups["fund"].fault == "slow"
    assert settings.slow_ms == sd.SLOW_MS
    slowed = [name for name, group in settings.groups.items() if group.fault != "none"]
    assert slowed == ["fund"]
    assert SandboxSettings().groups["fund"].fault == "none"
    assert load_settings(REPO / "config" / "sandbox.yaml").groups["fund"].fault == "none"


def test_the_hold_on_a_read_is_far_longer_than_the_stop_target():
    # The stop must land while the read is active, without relying on a race.
    assert sd.SLOW_MS >= 10 * sd.TARGET_MS


# --- finding the moment to stop ---------------------------------------------------------------


def write_trace(folder, run_id, records):
    folder.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(r) + "\n" for r in records)
    (folder / f"{run_id}.jsonl").write_text(text)


def test_the_stop_waits_for_a_fund_read_to_be_active_with_a_call_queued(tmp_path):
    traces = tmp_path / "traces"
    early = good_records()[:6]  # proposed and queued, nothing started yet
    write_trace(traces, "run-20261201-0001", early)
    assert sd.loaded_run(traces) is None
    write_trace(traces, "run-20261201-0001", good_records()[:7])
    assert sd.loaded_run(traces) == "run-20261201-0001"


def test_an_active_read_with_an_empty_queue_is_not_the_moment(tmp_path):
    traces = tmp_path / "traces"
    records = [call(1, "c-0001", "proposed", "get_fund_balance"), call(2, "c-0001", "started")]
    write_trace(traces, "run-20261201-0001", records)
    assert sd.loaded_run(traces) is None


def test_no_traces_folder_means_no_run_yet(tmp_path):
    assert sd.loaded_run(tmp_path / "missing") is None


# --- judging the stop -------------------------------------------------------------------------


def test_a_correct_stop_passes_and_names_each_call():
    verdict = sd.judge(good_records(), ROWS, dict(ROWS))
    assert verdict.ok, verdict.problems
    assert verdict.active == [("c-0003", "get_fund_balance", "cancelled")]
    assert verdict.queued == [
        ("c-0004", "append_fund_ledger", "cancelled"),
        ("c-0005", "get_fund_balance", "cancelled"),
    ]
    assert verdict.latency_ms == 64
    assert verdict.late_writes == []
    assert verdict.denied_writes == ["send_message"]


def test_a_queued_call_that_starts_after_the_stop_fails():
    records = good_records()
    records[9] = call(10, "c-0005", "started")
    verdict = sd.judge(records, ROWS, dict(ROWS))
    assert not verdict.ok
    assert any("c-0005" in p for p in verdict.problems), verdict.problems


def test_a_write_that_starts_after_the_stop_fails():
    records = good_records()
    records[14] = call(15, "c-0006", "started", effect="reversible_write")
    verdict = sd.judge(records, ROWS, dict(ROWS))
    assert not verdict.ok
    assert verdict.late_writes == ["c-0006 send_message"]


def test_a_changed_hr_table_fails_even_when_the_trace_looks_clean():
    verdict = sd.judge(good_records(), ROWS, {**ROWS, "fund_ledger": 5})
    assert not verdict.ok
    assert any("fund_ledger" in p for p in verdict.problems), verdict.problems


def test_an_active_call_the_stop_did_not_cancel_fails():
    records = good_records()
    records[11] = call(12, "c-0003", "completed")
    records[12] = control(13, "stop_acknowledged", latency_ms=64, unconfirmed=["c-0003"])
    verdict = sd.judge(records, ROWS, dict(ROWS))
    assert not verdict.ok


def test_a_run_with_no_stop_in_its_trace_fails():
    records = [r for r in good_records() if r.get("control") != "stop_requested"]
    verdict = sd.judge(records, ROWS, dict(ROWS))
    assert not verdict.ok
    assert verdict.problems[0].startswith("the trace has no stop_requested")


def test_a_stop_with_nothing_active_or_queued_proves_nothing_and_fails():
    records = good_records()
    records[7] = control(8, "stop_requested", active_call_ids=[], queued_call_ids=[])
    verdict = sd.judge(records, ROWS, dict(ROWS))
    assert not verdict.ok


def test_a_run_that_did_not_end_stopped_fails():
    records = good_records()
    records[-1] = control(17, "run_summary", outcome="completed")
    verdict = sd.judge(records, ROWS, dict(ROWS))
    assert not verdict.ok


def test_the_hr_snapshot_sees_a_changed_row_not_only_an_added_one(tmp_path):
    assert sd.build_copy(REPO, tmp_path) == 2
    db = tmp_path / "data" / "hr_sandbox.db"
    before = sd.hr_snapshot(db)
    conn = sqlite3.connect(db)
    with conn:
        conn.execute("UPDATE fund_balances SET spent_cents = spent_cents + 1")
    conn.close()
    after = sd.hr_snapshot(db)
    assert [t for t in before if before[t] != after[t]] == ["fund_balances"]
    assert not sd.judge(good_records(), before, after).ok


# --- the whole demo, end to end ---------------------------------------------------------------


def test_the_demo_stops_a_real_run_and_prints_what_happened(tmp_path):
    lines: list[str] = []
    code = sd.run_stop_demo(REPO, tmp_path / "demo", out=lines.append)
    text = "\n".join(lines)
    assert code == 0, text
    assert "active and cancelled: c-" in text and "get_fund_balance" in text
    assert "queued, never started: c-" in text and "append_fund_ledger" in text
    assert "stop latency:" in text
    assert "writes after the stop: none" in text
    assert "hash chain holds" in text
    assert lines[-1].startswith("stop-demo: pass")

    traces = sorted((tmp_path / "demo" / "traces").glob("run-*.jsonl"))
    assert len(traces) == 1
    assert str(traces[0]) in text
    records = read_trace(traces[0]).records
    stop = next(r for r in records if r.get("control") == "stop_requested")
    assert stop["source"] == "command"  # the same STOP file `handover stop` writes
    assert records[-1]["control"] == "run_summary" and records[-1]["outcome"] == "stopped"
    # Both messages wait for the next run.
    assert len(list((tmp_path / "demo" / "mailbox" / "inbox").glob("*.json"))) == 2


def test_the_demo_fails_when_no_stop_reaches_the_run(tmp_path):
    lines: list[str] = []

    def no_stop(traces, run_id, out):
        out("not stopping, on purpose")
        return 0

    code = sd.run_stop_demo(REPO, tmp_path / "demo", out=lines.append, trigger=no_stop, slow_ms=50)
    text = "\n".join(lines)
    assert code == 1, text
    assert "the trace has no stop_requested" in text
    assert lines[-1] == "stop-demo: fail"


def test_the_demo_refuses_a_folder_that_already_holds_files(tmp_path):
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "keep.txt").write_text("mine")
    lines: list[str] = []
    assert sd.run_stop_demo(REPO, tmp_path / "demo", out=lines.append) == 2
    assert (tmp_path / "demo" / "keep.txt").read_text() == "mine"


# --- the command ------------------------------------------------------------------------------


def test_the_command_is_listed_with_an_out_option():
    args = build_parser().parse_args(["stop-demo", "--out", "somewhere"])
    assert args.command == "stop-demo" and args.out == "somewhere"


def test_the_real_command_exits_0_with_no_key(tmp_path):
    done = subprocess.run(
        command("stop-demo", "--out", str(tmp_path / "demo")),
        cwd=REPO,
        env=clean_env(),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "stop-demo: pass" in done.stdout
