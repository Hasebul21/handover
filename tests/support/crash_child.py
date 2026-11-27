"""Child process for T-4: start a run, finish one call, then block in a second one forever.

The parent kills this process with SIGKILL while the second call is active.
Usage: python crash_child.py TRACES_DIR
"""

import asyncio
import sys
from pathlib import Path

from builders import tool_call
from fakes import FakeTool

from hr_steward.runtime.run import Runtime
from hr_steward.runtime.stub_model import ScriptedModel
from hr_steward.runtime.tools import Effect, ToolRegistry


def main(traces_dir: Path) -> None:
    registry = ToolRegistry()
    registry.register("get_leave_balance", Effect.READ, FakeTool("E006 annual leave balance 5"))
    registry.register("read_attendance", Effect.READ, FakeTool(block=True))
    run = Runtime(traces_dir, clock_today="2026-12-01").start_run(
        model=ScriptedModel([]), tools=registry
    )

    async def work() -> None:
        await run.dispatch(tool_call("get_leave_balance"))
        await run.dispatch(tool_call("read_attendance", {"employee_id": "E013"}, step=2))

    asyncio.run(work())


if __name__ == "__main__":
    main(Path(sys.argv[1]))
