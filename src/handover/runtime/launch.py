"""Process starts and the one local HTTP call that `handover tour` needs.

`handover verify` starts its checks as child commands here too (`run_handover`).

The single path keeps every process start and network connection inside `runtime/`, where
the transport counter sees it. The tour starts `handover run` as a child process, the same
command a person types, and asks the local portal to switch "Act as". It never reaches a
model or a tool adapter itself: the child process does that through its own dispatcher.
"""

import os
import signal
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

import httpx


class ChildResult(NamedTuple):
    returncode: int
    stdout: str
    stderr: str


def agent_command(*args: str) -> list[str]:
    return [sys.executable, "-m", "handover", *args]


def run_handover(
    root: Path, args: Sequence[str], env: Mapping[str, str], timeout_s: float
) -> ChildResult:
    """`handover ARGS` in `root` with exactly this environment, for `handover verify`."""
    done = subprocess.run(
        agent_command(*args),
        cwd=root,
        env=dict(env),
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    return ChildResult(done.returncode, done.stdout, done.stderr)


def run_once(root: Path, model: str, timeout_s: float = 600) -> tuple[int, str]:
    """`handover run --once --model MODEL` in `root`; the exit code and the error text."""
    done = subprocess.run(
        agent_command("run", "--once", "--model", model),
        cwd=root,
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    return done.returncode, done.stderr


def start_loop(root: Path, model: str, settings: Path | None) -> subprocess.Popen:
    """`handover run` with no `--once`: the unattended loop, in `root`."""
    args = ["run", "--model", model, "--poll-interval", "0.5"]
    if settings is not None:
        args += ["--settings", str(settings)]
    return subprocess.Popen(
        agent_command(*args),
        cwd=root,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )


def end_loop(proc: subprocess.Popen) -> None:
    """Let the loop end: after a stop it exits by itself; otherwise SIGINT, the same as
    Ctrl-C, which lets the current request finish."""
    try:
        proc.wait(timeout=5)
        return
    except subprocess.TimeoutExpired:
        proc.send_signal(signal.SIGINT)
    try:
        proc.wait(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()


def portal_act_as(portal: str, employee_id: str) -> str | None:
    """Ask the local portal to switch "Act as", as its picker does. None on success,
    otherwise the kind of error."""
    try:
        httpx.post(
            f"{portal.rstrip('/')}/api/act-as",
            json={"employee_id": employee_id},
            headers={"X-Portal-Request": "1"},
            timeout=5,
        ).raise_for_status()
    except httpx.HTTPError as exc:
        return type(exc).__name__
    return None


def tracked_paths(root: Path) -> frozenset[str]:
    """Every path git tracks under `root`, relative to it. Empty when `root` is not a git
    checkout, so a plain copy of the folders resets everything it holds."""
    try:
        done = subprocess.run(
            ["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True, timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    return frozenset(p for p in done.stdout.decode("utf-8", "replace").split("\0") if p)
