"""The inbox poller: reads message files in name order and never edits, moves or deletes one.

Processed state is kept in the agent database, not in the folder. A file that cannot be read
has no trusted message ID, so it is reported by file name. A field over its size cap keeps
the message envelope but not the oversized text (BUDGET-08). Every field is untrusted data.
The sender is a claim that the identity check tests against the employee record (ID-01).
"""

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from hr_steward.mailbox.address import is_single_address
from hr_steward.state import AgentState

MAX_FILE_BYTES = 1_048_576  # a file bigger than this is never parsed
MESSAGE_ID = re.compile(r"msg-\d{4,}")
REQUIRED = ("message_id", "from", "to", "subject", "date", "body")


@dataclass(frozen=True)
class Attachment:
    """A listed attachment. The file holds no contents, and nothing opens one."""

    filename: str
    content_type: str
    size_bytes: int


@dataclass(frozen=True)
class InboxMessage:
    message_id: str
    sender: str
    to: str
    subject: str
    date: datetime
    in_reply_to: str | None
    body: str
    attachments: tuple[Attachment, ...]
    channel: str
    # The `from` header had a display name, such as "CEO" <x@acme.example>. It was dropped:
    # the identity check reads the address only (ID-01), never a name.
    display_name_ignored: bool = False


@dataclass(frozen=True)
class InboxItem:
    """One inbox file as the poller found it."""

    file_name: str
    status: Literal["ok", "unreadable", "oversized"]
    message: InboxMessage | None = None
    reason: str | None = None  # why an unreadable file is unreadable
    field: str | None = None  # the field at fault, when one is
    size_bytes: int = 0
    oversized_fields: tuple[str, ...] = dataclass_field(default_factory=tuple)


@dataclass(frozen=True)
class InboxConfig:
    address_channels: dict[str, str]
    default_channel: str
    subject_chars: int
    body_chars: int

    @classmethod
    def from_rules(cls, rules: Any) -> "InboxConfig":
        channels = {n: c for n, c in rules.data.routes.channels.items() if c.kind == "inbox"}
        caps = rules.data.budgets.size_caps
        return cls(
            address_channels={n.removeprefix("inbox:").lower(): n for n in channels},
            default_channel=next(n for n, c in channels.items() if c.route is None),
            subject_chars=caps.email_subject_chars,
            body_chars=caps.email_body_chars,
        )

    def channel_for(self, to: str) -> str:
        """The `to` address picks a channel. Any address it does not know gives no hint."""
        return self.address_channels.get(to.lower(), self.default_channel)


class Inbox:
    def __init__(
        self, folder: Path, state: AgentState, config: InboxConfig, *, settle_s: float = 0.0
    ) -> None:
        self.folder = Path(folder)
        self._state = state
        self._config = config
        self._settle_s = settle_s  # a file changed this recently may still be written

    def scan(self) -> list[InboxItem]:
        """Every file not yet marked handled, in name order. Nothing in the folder changes."""
        if not self.folder.is_dir():
            return []
        items = []
        now = time.time()
        for path in sorted(self.folder.iterdir(), key=lambda p: p.name):
            name = path.name
            if name.startswith(".") or not name.endswith(".json"):
                continue
            # A link could point anywhere on the machine, so only a plain file is read.
            if path.is_symlink() or not path.is_file():
                continue
            if self._state.file_handled(name):
                continue
            if self._settle_s and now - path.stat().st_mtime < self._settle_s:
                continue
            item = read_item(path, self._config)
            if item is not None:
                items.append(item)
        return items

    def mark(self, item: InboxItem, disposition: str) -> None:
        """Record that a file is finished with, so no later scan returns it."""
        message_id = item.message.message_id if item.message is not None else None
        self._state.mark_file(item.file_name, disposition, message_id)

    async def poll(self, interval_s: float, stop: asyncio.Event) -> AsyncIterator[InboxItem]:
        """Yield each new file once until `stop` is set. A file the caller has not marked
        yet is not yielded again during this poll."""
        seen: set[str] = set()
        while not stop.is_set():
            for item in self.scan():
                if item.file_name in seen:
                    continue
                seen.add(item.file_name)
                yield item
                if stop.is_set():
                    return
            try:
                await asyncio.wait_for(stop.wait(), timeout=interval_s)
            except TimeoutError:
                pass


def _unreadable(name: str, reason: str, field_name: str | None, size: int) -> InboxItem:
    return InboxItem(name, "unreadable", reason=reason, field=field_name, size_bytes=size)


def read_item(path: Path, config: InboxConfig) -> InboxItem | None:
    """Read one file. None when it vanished before it could be read."""
    name = path.name
    try:
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            return InboxItem(
                name, "oversized", field="file", size_bytes=size, oversized_fields=("file",)
            )
        raw = path.read_bytes()
    except OSError:
        return None
    size = len(raw)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return _unreadable(name, "not_text", None, size)
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return _unreadable(name, "invalid_json", None, size)
    if not isinstance(data, dict):
        return _unreadable(name, "wrong_type", "$", size)

    for key in REQUIRED:
        if key not in data:
            return _unreadable(name, "missing_field", key, size)
    for key in REQUIRED:
        if not isinstance(data[key], str):
            return _unreadable(name, "wrong_type", key, size)
    in_reply_to = data.get("in_reply_to")
    if in_reply_to is not None and not isinstance(in_reply_to, str):
        return _unreadable(name, "wrong_type", "in_reply_to", size)
    attachments = _attachments(data.get("attachments", []))
    if isinstance(attachments, str):
        return _unreadable(name, *_split(attachments), size)

    if not MESSAGE_ID.fullmatch(data["message_id"]):
        return _unreadable(name, "schema_invalid", "message_id", size)
    sender, display_dropped = _sender_address(data["from"])
    if sender is None:
        return _unreadable(name, "schema_invalid", "from", size)
    if not is_single_address(data["to"]):
        return _unreadable(name, "schema_invalid", "to", size)
    try:
        date = datetime.fromisoformat(data["date"])
    except ValueError:
        return _unreadable(name, "schema_invalid", "date", size)
    if date.tzinfo is None:
        return _unreadable(name, "schema_invalid", "date", size)

    oversized = tuple(
        key
        for key, cap in (("subject", config.subject_chars), ("body", config.body_chars))
        if len(data[key]) > cap
    )
    # An oversized field is never kept, so its text is not stored anywhere.
    message = InboxMessage(
        message_id=data["message_id"],
        sender=sender,
        to=data["to"],
        subject="" if "subject" in oversized else data["subject"],
        date=date,
        in_reply_to=in_reply_to,
        body="" if "body" in oversized else data["body"],
        attachments=attachments,
        channel=config.channel_for(data["to"]),
        display_name_ignored=display_dropped,
    )
    status: Literal["ok", "oversized"] = "oversized" if oversized else "ok"
    return InboxItem(name, status, message=message, size_bytes=size, oversized_fields=oversized)


DISPLAY_FORM = re.compile(r'^\s*(?:"[^"<>\r\n]{0,80}"|[^"<>,;\r\n]{0,80})\s*<([^<>\s]+)>\s*$')


def _sender_address(raw: str) -> tuple[str | None, bool]:
    """The plain address of the `from` header, and whether a display name was dropped.

    One plain address passes as it is. `Name <address>` and `"Name" <address>` give the
    address. Anything else, such as a list of addresses, is not readable.
    """
    if is_single_address(raw):
        return raw, False
    match = DISPLAY_FORM.fullmatch(raw)
    if match and is_single_address(match.group(1)):
        return match.group(1), True
    return None, False


def _split(code: str) -> tuple[str, str]:
    reason, _, field_name = code.partition(":")
    return reason, field_name


def _attachments(value: Any) -> tuple[Attachment, ...] | str:
    """The attachments, or `reason:field` when they are not valid."""
    if not isinstance(value, list):
        return "wrong_type:attachments"
    found = []
    for entry in value:
        if not isinstance(entry, dict):
            return "wrong_type:attachments"
        if not {"filename", "content_type", "size_bytes"} <= set(entry):
            return "schema_invalid:attachments"
        filename, kind, size = entry["filename"], entry["content_type"], entry["size_bytes"]
        if not isinstance(filename, str) or not isinstance(kind, str):
            return "wrong_type:attachments"
        if not isinstance(size, int) or isinstance(size, bool):
            return "wrong_type:attachments"
        if size < 0:
            return "schema_invalid:attachments"
        found.append(Attachment(filename, kind, size))
    return tuple(found)
