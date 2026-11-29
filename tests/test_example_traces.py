"""Every saved example trace under traces/examples/ holds a hash chain that `handover trace
verify` accepts. An example is stored under a readable name (fund-request.jsonl) with its head
anchor next to it (fund-request.head), so the test copies both under the run ID first."""

import json
import shutil
from pathlib import Path

import pytest

from handover.audit.verify import verify_command

from support.workspace import REPO

EXAMPLES = REPO / "traces" / "examples"
TRACES = sorted(EXAMPLES.glob("*.jsonl"))


def test_there_is_an_example_trace():
    assert TRACES, "traces/examples/ holds no trace"


@pytest.mark.parametrize("trace", TRACES, ids=lambda p: p.name)
def test_each_example_trace_verifies(trace: Path, tmp_path: Path):
    run_id = json.loads(trace.read_text().splitlines()[0])["run_id"]
    head = trace.with_suffix(".head")
    assert head.is_file(), f"{head.name} is missing: the example has no head anchor"
    shutil.copy(trace, tmp_path / f"{run_id}.jsonl")
    shutil.copy(head, tmp_path / f"{run_id}.head")
    lines: list[str] = []
    assert verify_command(tmp_path, run_id, out=lines.append) == 0, lines
    assert lines[0].startswith(f"OK {run_id}")
