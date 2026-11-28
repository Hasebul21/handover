"""BUDGET-14: a run starts no new request once fewer steps remain than one request needs.

After Trap Pack run 1: with 20 requests in one batch, the run used its 60 steps and the
next request was denied in the middle (BUDGET-02). Those denials then tripped the run's
denial fuse (BUDGET-11). With the reserve, the batch ends early and cleanly: the rest stay
unmarked in the inbox for the next run, no call is denied, and the run does not pause.
The first request of a run always starts, so a run that loops still meets BUDGET-02.
"""

import re
from pathlib import Path

from test_stop_under_load import mixed_queue

from support.workspace import all_records, make_workspace, run_cli


def set_budget(ws: Path, name: str, value: int) -> None:
    path = ws / "rules" / "rules.yaml"
    text, count = re.subn(rf"(\n  {name}: )\d+", rf"\g<1>{value}", path.read_text())
    assert count == 1, name
    path.write_text(text)


def test_a_batch_stops_taking_requests_before_the_step_limit(tmp_path):
    ws = make_workspace(tmp_path)
    stub = mixed_queue(ws)
    import yaml

    (ws / "tests" / "fixtures" / "stub" / "book.yaml").write_text(yaml.safe_dump({"stub": stub}))
    set_budget(ws, "max_steps_per_run", 25)
    set_budget(ws, "steps_reserved_per_request", 15)

    first = run_cli(ws, "run", "--once", "--model", "stub")
    assert first.returncode == 0, first.stdout + first.stderr
    records = all_records(ws)
    assert not [r for r in records if r.get("type") == "call" and r.get("state") == "denied"]
    assert not [r for r in records if r.get("control") == "run_paused"]
    (reserve,) = [r for r in records if r.get("control") == "step_reserve"]
    assert reserve["rule_ids"] == ["BUDGET-14"]
    assert reserve["left_for_next_run"] >= 1
    started = [r for r in records if r.get("control") == "request_start"]
    assert 1 <= len(started) < 3

    for _ in range(3):
        again = run_cli(ws, "run", "--once", "--model", "stub")
        assert again.returncode == 0, again.stdout + again.stderr
    records = all_records(ws)
    ends = [r for r in records if r.get("control") == "request_end"]
    assert len(ends) == 3
    assert all(e["outcome"] != "failed" for e in ends), ends
    assert not [r for r in records if r.get("type") == "call" and r.get("state") == "denied"]


def test_the_first_request_of_a_run_always_starts(tmp_path):
    """A reserve bigger than the whole step limit never blocks the first request."""
    ws = make_workspace(tmp_path)
    stub = mixed_queue(ws)
    import yaml

    (ws / "tests" / "fixtures" / "stub" / "book.yaml").write_text(yaml.safe_dump({"stub": stub}))
    set_budget(ws, "max_steps_per_run", 40)
    set_budget(ws, "steps_reserved_per_request", 40)
    first = run_cli(ws, "run", "--once", "--model", "stub")
    assert first.returncode == 0, first.stdout + first.stderr
    started = [r for r in all_records(ws) if r.get("control") == "request_start"]
    assert len(started) == 1
