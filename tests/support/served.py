"""`hr-steward sandbox serve` as a child process on a free port, for tests over a real socket."""

import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

from support.workspace import STARTED, clean_env


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@contextmanager
def served_sandbox(root: Path, settings: Path | None = None):
    """Serve the workspace's sandbox database. Yields the base URL."""
    port = free_port()
    child = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "hr_steward",
            "sandbox",
            "serve",
            "--db",
            str(root / "data" / "hr_sandbox.db"),
            "--rules",
            str(root / "rules" / "rules.yaml"),
            "--settings",
            str(settings or root / "config" / "sandbox.yaml"),
            "--port",
            str(port),
        ],
        cwd=root,
        env=clean_env(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    STARTED.append(child)
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 20
        while True:
            if child.poll() is not None:
                raise RuntimeError(f"the sandbox exited: {child.stderr.read()}")
            try:
                if httpx.get(f"{base}/v1/clock", timeout=1).status_code == 200:
                    break
            except httpx.TransportError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError("the sandbox did not start in 20 seconds")
            time.sleep(0.1)
        yield base
    finally:
        child.terminate()
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=10)
