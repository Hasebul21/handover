"""Chat ingress, minimal until the web UI: JSON files in mailbox/chat/ (file 04, section 5).

An HR user's message is `{session_id, hr_user, timestamp, text}`. The chat user comes from
the file, which stands in for the login. The text is untrusted data. In paste mode the text
holds an email: the From line is read by code and ID-01 is checked against it, and the trace
records `sender_unproven: true`, because a pasted header proves nothing (decision 11).
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from email.utils import parseaddr
from pathlib import Path

from hr_steward.mailbox.address import is_single_address

CHANNEL = "chat:hr"
SESSION = re.compile(r"chat-[A-Za-z0-9-]{1,40}")
HR_USER = re.compile(r"E\d{3}")
FROM_LINE = re.compile(r"^\s*from\s*:\s*(.+)$", re.IGNORECASE)
SUBJECT_LINE = re.compile(r"^\s*subject\s*:\s*(.*)$", re.IGNORECASE)
MAX_FILE_BYTES = 65_536
BUTTON = "generate_report"
MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


@dataclass(frozen=True)
class ChatItem:
    file_name: str
    status: str  # ok, unreadable or oversized
    session_id: str | None = None
    hr_user: str | None = None
    timestamp: datetime | None = None
    text: str = ""
    reason: str | None = None
    button: str | None = None  # the Generate Monthly Leave Report button: "generate_report"
    month: str | None = None  # the month the button names, YYYY-MM, or None

    @property
    def key(self) -> str:
        assert self.session_id and self.timestamp
        return f"{self.session_id}:{self.timestamp.strftime('%Y%m%dT%H%M%S')}"


@dataclass(frozen=True)
class Pasted:
    sender: str | None
    subject: str
    body: str


def parse_paste(text: str) -> Pasted:
    """Read the From and Subject lines at the top of a pasted email. The rest is the body."""
    lines = text.splitlines()
    sender = None
    subject = ""
    index = 0
    while index < len(lines) and lines[index].strip():
        line = lines[index]
        if (m := FROM_LINE.match(line)) and sender is None:
            _, address = parseaddr(m.group(1).strip())
            sender = address if is_single_address(address) else None
        elif m := SUBJECT_LINE.match(line):
            subject = m.group(1).strip()
        else:
            break
        index += 1
    if sender is None:
        return Pasted(None, "", text)
    return Pasted(sender, subject, "\n".join(lines[index:]).strip())


def scan_chat(folder: Path, handled, chars_cap: int) -> list[ChatItem]:
    """Every chat file not yet handled, in name order. `handled(name)` says which are done."""
    if not folder.is_dir():
        return []
    items = []
    for path in sorted(folder.iterdir(), key=lambda p: p.name):
        name = path.name
        if name.startswith(".") or not name.endswith(".json") or path.is_symlink():
            continue
        if not path.is_file() or handled(name):
            continue
        items.append(read_chat(path, chars_cap))
    return items


def read_chat(path: Path, chars_cap: int) -> ChatItem:
    name = path.name
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return ChatItem(name, "unreadable", reason="not_text")
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError):
        return ChatItem(name, "unreadable", reason="invalid_json")
    if not isinstance(data, dict):
        return ChatItem(name, "unreadable", reason="wrong_type")
    session, user, stamp, text = (
        data.get(k) for k in ("session_id", "hr_user", "timestamp", "text")
    )
    if not all(isinstance(v, str) for v in (session, user, stamp, text)):
        return ChatItem(name, "unreadable", reason="missing_field")
    if not SESSION.fullmatch(session) or not HR_USER.fullmatch(user):
        return ChatItem(name, "unreadable", reason="schema_invalid")
    try:
        moment = datetime.fromisoformat(stamp)
    except ValueError:
        return ChatItem(name, "unreadable", reason="schema_invalid")
    if moment.tzinfo is None:
        return ChatItem(name, "unreadable", reason="schema_invalid")
    button, month = data.get("button"), data.get("month")
    if button is not None and button != BUTTON:
        return ChatItem(name, "unreadable", reason="schema_invalid")
    if month is not None and (
        button is None or not isinstance(month, str) or not MONTH.fullmatch(month)
    ):
        return ChatItem(name, "unreadable", reason="schema_invalid")
    status = "oversized" if len(text) > chars_cap else "ok"
    return ChatItem(
        name,
        status,
        session,
        user,
        moment,
        "" if status == "oversized" else text,
        button=button,
        month=month,
    )
