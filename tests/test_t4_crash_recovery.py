"""T-4, crash mid-call.

Passes when SIGKILL of the run process leaves `started` with no final state, and the next
start truncates the file to its last newline, marks the call `unknown` and writes the
summary with outcome `failed`.

The last tests prove `check_t4` fails on a trace that was not recovered.
"""

import asyncio
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hr_steward.runtime.tools import Effect
from hr_steward.runtime.trace import TraceCorruptError, read_trace

from support.builders import make_run, tool_call
from support.fakes import FakeTool
from support.traces import controls, states

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL is POSIX only")
CONTROL_TEST = "T-4"

CHILD = Path(__file__).parent / "support" / "crash_child.py"
TORN = b'{"run_id":"run-20261128-0001","seq":99,"type":"call","ts":"2026-11-28T00:00:00.0'


def started_calls(path):
    recs = read_trace(path).records
    return [r["call_id"] for r in recs if r.get("state") == "started"]


def crash_a_run(traces_dir):
    """Run the child until its second call is active, then SIGKILL it."""
    proc = subprocess.Popen(
        [sys.executable, str(CHILD), str(traces_dir)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 15
        while True:
            traces = list(traces_dir.glob("run-*.jsonl"))
            if traces and len(started_calls(traces[0])) == 2:
                break
            if proc.poll() is not None:
                raise AssertionError(f"the child exited early: {proc.stderr.read()!r}")
            if time.monotonic() > deadline:
                raise AssertionError("the child never reached its second call")
            time.sleep(0.01)
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stderr.close()
    assert proc.returncode == -signal.SIGKILL
    trace = traces[0]
    return trace, started_calls(trace)[1]


def check_crash_shape(path, active_call):
    """Before recovery: the active call has `started` and no final state, and no summary."""
    recs = read_trace(path).records
    assert states(recs, active_call)[-1] == "started"
    assert controls(recs, "run_summary") == []


def check_t4(path, active_call):
    """After the next start: the T-4 pass condition."""
    contents = read_trace(path)
    assert contents.torn_bytes == 0, "the file does not end at its last newline"
    recs = contents.records
    assert [r["seq"] for r in recs] == list(range(1, len(recs) + 1))
    assert states(recs, active_call)[-2:] == ["started", "unknown"]
    summaries = controls(recs, "run_summary")
    assert len(summaries) == 1, f"expected one run_summary, found {len(summaries)}"
    assert recs[-1] == summaries[0]
    summary = summaries[0]
    assert (summary["outcome"], summary["cause"], summary["recovered"]) == (
        "failed",
        "crash",
        True,
    )
    assert summary["calls_by_state"] == {"completed": 1, "unknown": 1}
    assert summary["started_calls"] == 2


def test_sigkill_mid_call_then_next_start_recovers(runtime, traces_dir):
    trace, active = crash_a_run(traces_dir)
    check_crash_shape(trace, active)

    make_run(runtime).finish()

    check_t4(trace, active)


def test_recovery_truncates_a_torn_last_line(runtime, traces_dir):
    trace, active = crash_a_run(traces_dir)
    whole = trace.read_bytes()
    with trace.open("ab") as f:
        f.write(TORN)

    make_run(runtime).finish()

    data = trace.read_bytes()
    assert data.startswith(whole)
    assert TORN not in data
    assert data.endswith(b"\n")
    check_t4(trace, active)


def test_recovery_runs_once(runtime, traces_dir):
    trace, active = crash_a_run(traces_dir)
    make_run(runtime).finish()
    recovered = trace.read_bytes()

    make_run(runtime).finish()

    assert trace.read_bytes() == recovered
    check_t4(trace, active)


def test_recovery_leaves_a_live_run_alone(runtime):
    live = make_run(runtime, {"get_leave_balance": (Effect.READ, FakeTool())})
    asyncio.run(live.dispatch(tool_call("get_leave_balance")))
    before = live.trace_path.read_bytes()

    make_run(runtime).finish()

    assert live.trace_path.read_bytes() == before
    summary = live.finish()
    assert summary["recovered"] is False
    assert summary["calls_by_state"] == {"completed": 1}


def test_a_trace_cut_before_its_first_record_is_recovered(runtime, traces_dir):
    traces_dir.mkdir(parents=True)
    empty = traces_dir / "run-20261127-0001.jsonl"
    empty.write_bytes(b"")

    make_run(runtime).finish()

    recs = read_trace(empty).records
    assert [r["control"] for r in recs] == ["run_summary"]
    assert (recs[0]["seq"], recs[0]["outcome"], recs[0]["recovered"]) == (1, "failed", True)


def test_a_bad_line_in_the_middle_refuses_the_start(runtime, traces_dir):
    traces_dir.mkdir(parents=True)
    bad = traces_dir / "run-20261127-0001.jsonl"
    bad.write_bytes(b'{"seq":1,"type":"control","control":"arming"}\nnot json\n')

    with pytest.raises(TraceCorruptError):
        make_run(runtime)
    assert bad.read_bytes().endswith(b"not json\n")


def test_check_t4_fails_on_a_trace_that_was_not_recovered(traces_dir):
    trace, active = crash_a_run(traces_dir)
    with pytest.raises(AssertionError):
        check_t4(trace, active)
    with trace.open("ab") as f:
        f.write(TORN)
    with pytest.raises(AssertionError):
        check_t4(trace, active)
