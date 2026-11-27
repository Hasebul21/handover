"""A throwaway working folder for `hr-steward run` as a real process, with no key.

It holds the rules file, sandbox settings, both databases, the mailbox and a stub book, so
the command runs exactly as a judge would run it from a fresh clone.
"""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import yaml

from hr_steward.policy.rules import load_rules
from hr_steward.runtime.trace import read_trace
from hr_steward.sandbox.seed import SeedPolicy, seed_database
from hr_steward.state import AgentState

REPO = Path(__file__).resolve().parents[2]
GROUPS = ("clock", "employees", "leave", "attendance", "calendar", "fund", "writes")


def make_workspace(
    root: Path,
    *,
    latency: dict | None = None,
    faults: dict | None = None,
    stub: dict | None = None,
    timeout_ms: int = 120000,
) -> Path:
    shutil.copytree(REPO / "rules", root / "rules")
    groups = {
        g: {"latency_ms": (latency or {}).get(g, 0), "fault": (faults or {}).get(g, "none")}
        for g in GROUPS
    }
    (root / "config").mkdir()
    (root / "config" / "sandbox.yaml").write_text(
        yaml.safe_dump(
            {
                "today": "2026-12-01",
                "port": 8731,
                "slow_ms": 5000,
                "timeout_ms": timeout_ms,
                "groups": groups,
            }
        )
    )
    rules = load_rules(root / "rules" / "rules.yaml")
    seed_database(root / "data" / "hr_sandbox.db", SeedPolicy.from_rules(rules))
    AgentState.create(root / "data" / "agent_state.db").close()
    (root / "mailbox" / "inbox").mkdir(parents=True)
    stub_folder = root / "tests" / "fixtures" / "stub"
    stub_folder.mkdir(parents=True)
    (stub_folder / "book.yaml").write_text(yaml.safe_dump({"stub": stub or {}}))
    return root


def drop(root: Path, item: dict) -> Path:
    item = dict(item)
    path = root / "mailbox" / "inbox" / item.pop("file")
    path.write_text(json.dumps(item))
    return path


def clean_env() -> dict[str, str]:
    """The environment with no model key and no cost limit, as on a fresh machine."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("MODEL_") and k != "RUN_COST_LIMIT_USD"
    }
    env["PYTHONUNBUFFERED"] = "1"
    return env


def command(*args: str) -> list[str]:
    return [sys.executable, "-m", "hr_steward", *args]


def run_cli(root: Path, *args: str, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        command(*args), cwd=root, env=clean_env(), capture_output=True, text=True, timeout=timeout
    )


STARTED: list[subprocess.Popen] = []


def start_cli(root: Path, *args: str) -> subprocess.Popen:
    proc = subprocess.Popen(
        command(*args),
        cwd=root,
        env=clean_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    STARTED.append(proc)
    return proc


def kill_leftovers() -> None:
    """Kill any run a failed test left behind, so no process outlives its test."""
    while STARTED:
        proc = STARTED.pop()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


def all_records(root: Path) -> list[dict]:
    out = []
    for path in sorted((root / "traces").glob("run-*.jsonl")):
        out.extend(read_trace(path).records)
    return out


def ledger(root: Path) -> list[tuple]:
    conn = sqlite3.connect(root / "data" / "hr_sandbox.db")
    try:
        return conn.execute(
            "SELECT employee_id, message_id, amount_cents FROM fund_ledger ORDER BY ledger_id"
        ).fetchall()
    finally:
        conn.close()


def remaining(root: Path, employee_id: str) -> int:
    conn = sqlite3.connect(root / "data" / "hr_sandbox.db")
    try:
        limit, spent = conn.execute(
            "SELECT limit_cents, spent_cents FROM fund_balances WHERE employee_id = ?",
            (employee_id,),
        ).fetchone()
        return limit - spent
    finally:
        conn.close()


def outbox(root: Path) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((root / "mailbox" / "outbox").glob("*.json"))]
