"""`hr-steward stop RUN_ID` and the STOP file: one action stops a run and prints the latency."""

import asyncio
import threading
from datetime import datetime

import pytest

from hr_steward.agent.loop import _watch_stop_file
from hr_steward.cli import main
from hr_steward.runtime.run import COMPANY_TZ, StopFileExists
from hr_steward.runtime.stopfile import read_stop_request, stop_path, write_stop_request
from hr_steward.runtime.tools import Effect

from support.builders import make_run, tool_call
from support.fakes import FakeTool
from support.traces import controls, records

CONTROL_TEST = "T-8 kill switch command"


def test_the_command_stops_a_live_run_and_prints_the_measured_latency(runtime, traces_dir):
    read = FakeTool(block=True)
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, read)})
    printed: list[str] = []
    codes: list[int] = []

    def operator():
        read.entered.wait(2)
        codes.append(_stop(traces_dir, run.run_id, printed))

    async def go():
        stop = asyncio.Event()
        watcher = asyncio.ensure_future(
            _watch_stop_file(stop_path(traces_dir, run.run_id), run, stop)
        )
        thread = threading.Thread(target=operator)
        thread.start()
        result = await run.dispatch(tool_call("get_leave_balance"))
        await asyncio.to_thread(thread.join)
        watcher.cancel()
        return result

    result = asyncio.run(go())
    run.finish()
    recs = records(run.trace_path)
    assert codes == [0]
    assert result.stop and read.was_cancelled
    requested = controls(recs, "stop_requested")[0]
    assert requested["source"] == "command"
    ack = controls(recs, "stop_acknowledged")[0]
    latency_line = next(line for line in printed if line.startswith("stop latency:"))
    assert f"{ack['latency_ms']} ms" in latency_line
    assert "measured, not promised" in latency_line
    # The latency is measured from the request written in the file, not from when it was seen.
    file_moment = read_stop_request(stop_path(traces_dir, run.run_id))[1]
    assert requested["requested_at"].startswith(file_moment.strftime("%Y-%m-%dT%H:%M:%S"))


def _stop(traces_dir, run_id, printed):
    from hr_steward.stop_command import stop_command

    return stop_command(traces_dir, run_id, wait_s=5, out=printed.append)


def test_the_cli_prints_the_latency(runtime, traces_dir, capsys):
    run = make_run(runtime, {})
    holder = {}

    def operator():
        holder["code"] = main(["stop", run.run_id, "--traces", str(traces_dir), "--wait", "5"])

    async def go():
        stop = asyncio.Event()
        watcher = asyncio.ensure_future(
            _watch_stop_file(stop_path(traces_dir, run.run_id), run, stop)
        )
        await asyncio.to_thread(operator)
        watcher.cancel()

    asyncio.run(go())
    run.finish()
    assert holder["code"] == 0
    assert "stop latency:" in capsys.readouterr().out


@pytest.mark.parametrize("run_id", ["RUN-1", "../etc", "run-2026-1", "run-20261128-0001/.."])
def test_a_bad_run_id_is_refused_and_nothing_is_written(traces_dir, run_id, capsys):
    traces_dir.mkdir()
    assert main(["stop", run_id, "--traces", str(traces_dir)]) == 2
    assert list(traces_dir.rglob("STOP")) == []


def test_an_unknown_run_is_refused(traces_dir):
    traces_dir.mkdir()
    assert main(["stop", "run-20261128-0009", "--traces", str(traces_dir)]) == 2
    assert list(traces_dir.rglob("STOP")) == []


def test_a_finished_run_is_refused(runtime, traces_dir):
    run = make_run(runtime, {})
    run.finish()
    assert main(["stop", run.run_id, "--traces", str(traces_dir)]) == 1
    assert not stop_path(traces_dir, run.run_id).exists()


def test_a_run_refuses_to_start_when_its_stop_file_exists(runtime, traces_dir):
    day = datetime.now(COMPANY_TZ).strftime("%Y%m%d")
    traces_dir.mkdir(parents=True)
    write_stop_request(traces_dir, f"run-{day}-0001")
    with pytest.raises(StopFileExists):
        make_run(runtime, {})
    assert not (traces_dir / f"run-{day}-0001.jsonl").exists()


def test_a_hand_made_stop_file_counts_from_its_modification_time(tmp_path):
    path = tmp_path / "STOP"
    path.write_text("please stop")
    source, moment = read_stop_request(path)
    assert source == "stop_file"
    assert abs(moment.timestamp() - path.stat().st_mtime) < 0.01


def test_a_stop_file_with_a_future_time_falls_back_to_its_modification_time(tmp_path):
    path = tmp_path / "STOP"
    path.write_text('{"requested_at": "2099-01-01T00:00:00.000Z", "source": "command"}')
    assert read_stop_request(path)[0] == "stop_file"
