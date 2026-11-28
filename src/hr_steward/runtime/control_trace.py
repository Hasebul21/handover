"""Control traces: the records that the portal and the tour write, outside any agent run.

A run's trace has one writer, the run itself, so another process may never append to it.
The portal server and the tour script each open their own file instead,
`traces/control-<source>-<stamp>.jsonl`, with the same hash-chained `TraceWriter`. The
records are `type: control`: `act_as_changed`, `portal_stop`, `portal_reset` and
`tour_scene`, for example. Files that start with `run-` are agent runs; these never do, so
recovery and the request read model never mistake one for a run.
"""

import re
import threading
from pathlib import Path
from typing import Any

from hr_steward import clock
from hr_steward.runtime.trace import TraceWriter

PREFIX = "control-"
SOURCE = re.compile(r"[a-z]{2,12}")


def control_files(traces_dir: Path) -> list[Path]:
    return sorted(traces_dir.glob(f"{PREFIX}*.jsonl")) if traces_dir.is_dir() else []


class ControlTrace:
    """One process's control trace. The file is made on the first record, and made again
    if a reset moved it away, so a record is never written into an archived file."""

    def __init__(self, traces_dir: Path, source: str) -> None:
        if not SOURCE.fullmatch(source):
            raise ValueError("a control trace source is a short lowercase word")
        self.traces_dir = Path(traces_dir)
        self.source = source
        self._lock = threading.Lock()
        self._writer: TraceWriter | None = None

    @property
    def path(self) -> Path | None:
        return self._writer.path if self._writer is not None else None

    def append(self, control: str, **fields: Any) -> dict[str, Any]:
        with self._lock:
            writer = self._writer
            if writer is None or not writer.path.exists():
                if writer is not None:
                    writer.close()
                writer = self._writer = self._open()
            return writer.append({"type": "control", "control": control, **fields}, fsync=True)

    def close(self) -> None:
        with self._lock:
            if self._writer is not None:
                self._writer.close()
                self._writer = None

    def _open(self) -> TraceWriter:
        self.traces_dir.mkdir(parents=True, exist_ok=True)
        stamp = clock.utc_now().strftime("%Y%m%dT%H%M%S%fZ")
        for n in range(100):
            name = f"{PREFIX}{self.source}-{stamp}" + (f"-{n}" if n else "")
            path = self.traces_dir / f"{name}.jsonl"
            try:
                return TraceWriter.create(path, name)
            except FileExistsError:
                continue
        raise FileExistsError("no free control trace name")
