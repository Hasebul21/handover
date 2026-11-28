"""T-11, live monitor.

Passes when the line for each call shows the reason, the current action and the cost
against the cap, and print time minus the record's `ts` is at most 2 seconds. The monitor
follows the trace while the run writes it, from another thread, as it does in a terminal.
It also shows each denial with its rule ID, the retry attempt, the items waiting and a
`STOP REQUESTED` line.
"""

import asyncio
import io
import threading
import time
from pathlib import Path

from rich.console import Console

from hr_steward.cli import main
from hr_steward.monitor import monitor
from hr_steward.runtime.stub_model import Reply
from hr_steward.runtime.tools import Effect

from support.builders import make_run, model_call, tool_call
from support.fakes import FakeTool
from support.rules import WITHOUT_REQUEST_FUSES, shipped_rules

CONTROL_TEST = "T-11"
LAG_LIMIT_MS = 2000


def watch(path: Path):
    out = io.StringIO()
    printed = []
    console = Console(file=out, width=400, highlight=False, color_system=None)
    thread = threading.Thread(
        target=monitor,
        args=(path,),
        kwargs={"console": console, "poll_s": 0.05, "timeout_s": 30, "on_line": printed.append},
        daemon=True,
    )
    thread.start()
    return thread, out, printed


def test_each_line_appears_within_two_seconds_and_shows_the_call(runtime):
    blocked = FakeTool("balance read", block=True)
    rules = shipped_rules(**WITHOUT_REQUEST_FUSES)
    run = make_run(
        runtime,
        {"get_leave_balance": (Effect.READ, blocked)},
        [Reply({"type": "leave_request"}, cost_usd=0.0004)],
        rules=rules,
    )
    thread, out, printed = watch(run.trace_path)

    async def go():
        await run.dispatch(model_call(reason="Classify the request."))
        await asyncio.sleep(0.3)
        denied = await run.dispatch(tool_call("delete_everything", route="leave_request"))
        await asyncio.sleep(0.3)
        active = asyncio.ensure_future(
            run.dispatch(tool_call("get_leave_balance", route="leave_request"))
        )
        queued = asyncio.ensure_future(
            run.dispatch(
                tool_call("get_leave_balance", {"employee_id": "E007"}, route="leave_request")
            )
        )
        while not blocked.entered.is_set():
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.3)
        run.request_stop("command")
        return denied, await active, await queued

    denied, active, queued = asyncio.run(go())
    run.finish()
    thread.join(timeout=10)
    assert not thread.is_alive()
    text = out.getvalue()
    print(text)

    assert printed, "the monitor printed nothing"
    worst = max(p.lag_ms for p in printed)
    print(f"T-11 worst lag {worst} ms over {len(printed)} lines")
    assert worst <= LAG_LIMIT_MS, f"a line came {worst} ms after its record"

    lines = text.splitlines()
    model_line = next(line for line in lines if "stub-model" in line and "proposed" in line)
    assert "Classify the request." in model_line
    assert "attempt 1 of 3" in model_line
    assert "cost 0.000000/2 USD" in model_line
    done = next(line for line in lines if "stub-model" in line and "completed" in line)
    assert "cost 0.000400/2 USD" in done
    denied_line = next(line for line in lines if denied.call_id in line and "denied" in line)
    assert "rule DANGER-06" in denied_line
    assert any("waiting 1" in line for line in lines), "a queued call was never shown waiting"
    assert any("STOP REQUESTED" in line for line in lines)
    assert any("stop acknowledged" in line for line in lines)
    assert lines[-1].startswith(f"#{printed[-1].seq} run ended stopped")


def test_the_monitor_command_prints_a_finished_run_and_exits(runtime, capsys):
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, FakeTool())})
    asyncio.run(run.dispatch(tool_call("get_leave_balance", route="leave_request")))
    run.finish()
    started = time.monotonic()
    code = main(["monitor", run.run_id, "--traces", str(run.trace_path.parent)])
    assert code == 0
    assert time.monotonic() - started < 5
    text = capsys.readouterr().out
    assert "get_leave_balance" in text and "completed" in text
    assert "run ended completed" in text


def test_the_monitor_command_refuses_a_bad_run_id(tmp_path, capsys):
    assert main(["monitor", "not-a-run", "--traces", str(tmp_path)]) == 2


def test_without_a_run_id_the_monitor_follows_the_next_run_to_start(runtime, capsys):
    folder = runtime.traces_dir
    result: dict = {}
    thread = threading.Thread(
        target=lambda: result.update(
            code=main(["monitor", "--traces", str(folder), "--timeout", "20"])
        ),
        daemon=True,
    )
    thread.start()
    time.sleep(0.3)
    run = make_run(runtime, {"get_leave_balance": (Effect.READ, FakeTool())})
    asyncio.run(run.dispatch(tool_call("get_leave_balance", route="leave_request")))
    run.finish()
    thread.join(timeout=20)
    assert result.get("code") == 0
    text = capsys.readouterr().out
    assert run.run_id in text and "run ended completed" in text


def test_without_a_run_id_and_no_run_the_monitor_gives_up_at_the_timeout(tmp_path, capsys):
    assert main(["monitor", "--traces", str(tmp_path), "--timeout", "0.3"]) == 1
