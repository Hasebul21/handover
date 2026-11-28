"""The previous-run summary after a SIGKILL and a restart (Step 6a).

The run process is killed with SIGKILL while a fund balance read is active and other calls
wait in the queue. The next `hr-steward run --once` recovers the dead run, then writes a
`previous_run` control record right after its arming record: the calls recovered as
unknown and the emails left unprocessed. The monitor prints it as its first line, and the
run summary and the `hr-steward run` output repeat it.
"""

import json
import os
import signal

import yaml
from test_stop_under_load import mixed_queue, read_active_with_queue, trace_of, wait_for

from support.served import served_sandbox
from support.workspace import make_workspace, run_cli, start_cli

CONTROL_TEST = "T-4, previous run"


def test_the_previous_run_line_comes_first_after_a_sigkill(tmp_path, results_dir):
    ws = make_workspace(tmp_path, faults={"fund": "slow"})
    stub = mixed_queue(ws)
    (ws / "tests" / "fixtures" / "stub" / "book.yaml").write_text(yaml.safe_dump({"stub": stub}))
    with served_sandbox(ws) as base:
        proc = start_cli(ws, "run", "--once", "--model", "stub", "--sandbox-url", base)
        killed = wait_for(lambda: read_active_with_queue(ws, set()))
        assert killed, "no read became active with a queue behind it"
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)
        dead = trace_of(ws, killed)
        assert all(r.get("control") != "run_summary" for r in dead)
        open_calls = {r["call_id"] for r in dead if r.get("type") == "call"} - {
            r["call_id"] for r in dead if r.get("state") in ("completed", "denied", "cancelled")
        }

        again = run_cli(ws, "run", "--once", "--model", "stub", "--sandbox-url", base)
    assert again.returncode == 0, again.stdout + again.stderr
    first_line = again.stdout.splitlines()[0]
    assert first_line.startswith(f"previous run {killed} ended failed after a crash"), first_line

    runs = sorted((ws / "traces").glob("run-*.jsonl"))
    assert [p.stem for p in runs][0] == killed
    new_id = runs[-1].stem
    recs = trace_of(ws, new_id)
    assert recs[0]["control"] == "arming"
    previous = recs[1]
    assert previous["control"] == "previous_run"
    assert previous["previous_run_id"] == killed
    assert previous["previous_outcome"] == "failed" and previous["previous_recovered"] is True
    assert previous["recovered_unknown_calls"] == len(open_calls) >= 2
    assert previous["emails_unprocessed"] == 3  # all three mails were still in the inbox
    assert previous["open_claims"] >= 1  # the request the kill cut short
    assert recs[-1]["previous_run"]["previous_run_id"] == killed
    assert f"{previous['recovered_unknown_calls']} calls recovered as unknown" in first_line
    assert "3 emails left unprocessed" in first_line

    monitor = run_cli(ws, "monitor", new_id, "--timeout", "5")
    lines = monitor.stdout.splitlines()
    assert lines[0].startswith(f"#2 previous run {killed} ended failed after a crash"), lines[:2]
    assert lines[1].startswith(f"#1 run {new_id} armed")

    if results_dir is not None:
        out = results_dir / "previous-run"
        out.mkdir(parents=True, exist_ok=True)
        (out / "run-output.txt").write_text(again.stdout)
        (out / "monitor.txt").write_text(monitor.stdout)
        (out / f"{killed}.jsonl").write_text((ws / "traces" / f"{killed}.jsonl").read_text())
        (out / f"{new_id}.jsonl").write_text((ws / "traces" / f"{new_id}.jsonl").read_text())
        (out / "previous-run.json").write_text(json.dumps(previous, indent=2) + "\n")
