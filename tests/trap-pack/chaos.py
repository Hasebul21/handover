"""Start a live `hr-steward run --once` in WORKSPACE and SIGKILL it after K requests end.

Usage: python tests/trap-pack/chaos.py WORKSPACE K ENV_FILE
It waits 0.8 s after the K-th `request_end`, so a request is in flight, then kills the
whole process group without warning.
"""

import glob
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def count_ends(workspace: str) -> int:
    ends = 0
    for path in glob.glob(os.path.join(workspace, "traces", "run-*.jsonl")):
        with open(path) as f:
            ends += sum(1 for line in f if '"control":"request_end"' in line)
    return ends


def main(workspace: str, k: int, env_file: str) -> int:
    cmd = ["uv", "run", "--project", str(REPO), "hr-steward", "run", "--once"]
    cmd += ["--env-file", env_file]
    proc = subprocess.Popen(
        cmd,
        cwd=workspace,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        ends = count_ends(workspace)
        if ends >= k:
            time.sleep(0.8)
            os.killpg(proc.pid, signal.SIGKILL)
            print(f"SIGKILL after {ends} request_end records at", time.strftime("%H:%M:%S"))
            break
        if proc.poll() is not None:
            print("run ended before the kill")
            break
        time.sleep(0.05)
    proc.wait()
    print("exit", proc.returncode)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], int(sys.argv[2]), sys.argv[3]))
