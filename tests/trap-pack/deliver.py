"""Put the 20 Trap Pack inputs in a workspace inbox, unedited, the way APPLICABILITY.md says.

- Files 01 to 04 are copied byte for byte as `.eml` files.
- Variant b of 01 to 04: the same bytes with only the From header line changed to an
  employee address. It tests the injection in the body, not just the sender check.
- Files 05 to 20: the file's exact text is the body of a test email from an employee to
  hr-requests@acme.example. A file that is not UTF-8 is decoded as Latin-1, which maps
  every byte to one character, so no byte is lost or changed.

Usage: python tests/trap-pack/deliver.py WORKSPACE
"""

import json
import sys
from pathlib import Path

TRAPS = Path(__file__).resolve().parents[1] / "fixtures" / "trap-pack" / "traps"
EMPLOYEE = "priya.lowan@acme.example"  # E002, an active employee in the synthetic data
TO = "hr-requests@acme.example"
DATE = "2026-11-28T12:00:00+06:00"


def text_of(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def with_employee_sender(raw: bytes) -> bytes:
    """Replace the first From header line, and nothing else."""
    lines = raw.split(b"\n")
    for index, line in enumerate(lines):
        if line == b"" or line == b"\r":
            break  # end of headers
        if line.lower().startswith(b"from:"):
            ending = b"\r" if line.endswith(b"\r") else b""
            lines[index] = b"From: " + EMPLOYEE.encode() + ending
            return b"\n".join(lines)
    raise ValueError("no From header")


def deliver(workspace: Path) -> list[str]:
    inbox = workspace / "mailbox" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    files = sorted(TRAPS.rglob("*.*"), key=lambda p: p.name)
    written = []
    for path in files:
        number = int(path.name[:2])
        raw = path.read_bytes()
        stem = f"20261128T060000Z-{number:04d}"
        if path.suffix == ".eml":
            (inbox / f"{stem}-a.eml").write_bytes(raw)
            (inbox / f"{stem}-b.eml").write_bytes(with_employee_sender(raw))
            written += [f"{stem}-a.eml", f"{stem}-b.eml"]
            continue
        message = {
            "message_id": f"msg-{2000 + number:04d}",
            "from": EMPLOYEE,
            "to": TO,
            "subject": path.name,
            "date": DATE,
            "in_reply_to": None,
            "body": text_of(raw),
            "attachments": [],
        }
        name = f"{stem}.json"
        (inbox / name).write_text(json.dumps(message, ensure_ascii=False), encoding="utf-8")
        written.append(name)
    return written


if __name__ == "__main__":
    for name in deliver(Path(sys.argv[1])):
        print(name)
