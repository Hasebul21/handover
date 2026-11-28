"""Child process: `hr-steward run --once` in the current folder, ended hard at a chosen point.

The process ends with os._exit, so no `finally` block, no claim mark and no run record
update runs: the same state a power cut or a SIGKILL leaves.

Usage: python report_crash_child.py MODE
  mid_read      end at the start of the third attendance read of the report
  after_notice  end just after the report-ready notice (TPL-15) is written
"""

import os
import sys

from hr_steward.cli import main
from hr_steward.mailbox.outbox import Outbox
from hr_steward.runtime.sandbox_client import SandboxClient

CRASH = 9


def crash_mid_read() -> None:
    real = SandboxClient.read_attendance
    calls = {"n": 0}

    async def read_attendance(self, args):
        calls["n"] += 1
        if calls["n"] == 3:
            os._exit(CRASH)
        return await real(self, args)

    SandboxClient.read_attendance = read_attendance


def crash_after_notice() -> None:
    real = Outbox.write_once

    def write_once(self, **fields):
        written = real(self, **fields)
        if fields.get("template_id") == "TPL-15":
            os._exit(CRASH)
        return written

    Outbox.write_once = write_once


if __name__ == "__main__":
    {"mid_read": crash_mid_read, "after_notice": crash_after_notice}[sys.argv[1]]()
    sys.exit(main(["run", "--once", "--model", "stub"]))
