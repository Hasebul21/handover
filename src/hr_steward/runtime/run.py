"""Starting a run: allocate its ID, open its trace and write the arming record."""

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from hr_steward.runtime.dispatcher import CallResult, Dispatcher, Proposal
from hr_steward.runtime.hooks import HookSet
from hr_steward.runtime.model import ModelClient
from hr_steward.runtime.tools import ToolRegistry
from hr_steward.runtime.trace import TraceWriter

COMPANY_TZ = timezone(timedelta(hours=6))  # Asia/Dhaka, no daylight saving
RUN_FILE = re.compile(r"^run-(\d{8})-(\d{4})\.jsonl$")


class Runtime:
    """Owns the traces folder. Every run starts here."""

    def __init__(self, traces_dir: Path, *, clock_today: str | None = None) -> None:
        self.traces_dir = Path(traces_dir)
        self.clock_today = clock_today

    def start_run(
        self,
        *,
        model: ModelClient,
        tools: ToolRegistry,
        hooks: HookSet | None = None,
        budgets: dict[str, Any] | None = None,
        scope: dict[str, Any] | None = None,
    ) -> "Run":
        self.traces_dir.mkdir(parents=True, exist_ok=True)
        run_id, writer = self._new_trace()
        today = self.clock_today or datetime.now(COMPANY_TZ).date().isoformat()
        writer.append(
            {
                "type": "control",
                "control": "arming",
                "clock_today": today,
                "model_impl": model.impl,
                "budgets": budgets,
                "scope": scope,
            },
            fsync=True,
        )
        dispatcher = Dispatcher(writer, model=model, tools=tools, hooks=hooks)
        return Run(run_id=run_id, trace_path=writer.path, dispatcher=dispatcher)

    def _new_trace(self) -> tuple[str, TraceWriter]:
        day = datetime.now(COMPANY_TZ).strftime("%Y%m%d")
        used = [
            int(m.group(2))
            for p in self.traces_dir.glob(f"run-{day}-*.jsonl")
            if (m := RUN_FILE.match(p.name))
        ]
        number = max(used, default=0) + 1
        while True:
            run_id = f"run-{day}-{number:04d}"
            try:
                return run_id, TraceWriter.create(self.traces_dir / f"{run_id}.jsonl", run_id)
            except FileExistsError:
                number += 1


class Run:
    def __init__(self, *, run_id: str, trace_path: Path, dispatcher: Dispatcher) -> None:
        self.run_id = run_id
        self.trace_path = trace_path
        self.dispatcher = dispatcher
        self.writer = dispatcher.writer

    async def dispatch(self, proposal: Proposal) -> CallResult:
        return await self.dispatcher.dispatch(proposal)

    def request_stop(self, source: str = "command") -> bool:
        """Stop the run. No call starts after this. Safe from any thread."""
        return self.dispatcher.request_stop(source)

    def close(self) -> None:
        self.writer.close()
