"""The inbox poller: reads message files in name order and never edits or deletes one.

Processed state is kept in the agent database. Once a file is finished with, `mark` renames
it into processed/<run ID>/ next to the inbox, so the inbox holds only mail that still waits.
A file that cannot be read has no trusted message ID, so it is reported by file name. A field
over its size cap keeps the message envelope but not the oversized text (BUDGET-08). Every
field is untrusted data. The sender is a claim that the identity check tests against the
employee record (ID-01).
"""

import asyncio
import email
import email.policy
import email.utils
import hashlib
import json
import os
import re
import time
import unicodedata
from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Literal

from handover.mailbox.address import is_single_address
from handover.state import AgentState

MAX_FILE_BYTES = 1_048_576  # a file bigger than this is never parsed
SUFFIXES = (".json", ".eml")
MESSAGE_ID = re.compile(r"msg-\d{4,}")
REQUIRED = ("message_id", "from", "to", "subject", "date", "body")
PROCESSED = "processed"  # the folder beside the inbox that finished mail is renamed into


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
    source_format: Literal["json", "eml"] = "json"
    header_message_id: str | None = None  # an .eml Message-ID header, traced only
    # Parts of an .eml that were seen and not read, such as "reply_to" or "text/html".
    ignored_parts: tuple[str, ...] = ()
    # Words in an unread HTML part that the plain part lacks: hidden text is traced.
    hidden_html_words: int = 0
    # Invisible format characters, such as zero-width spaces, removed from subject and body.
    invisible_removed: int = 0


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
    mtime: float = 0.0  # when the file was last written, in seconds since the epoch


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
        self,
        folder: Path,
        state: AgentState,
        config: InboxConfig,
        *,
        settle_s: float = 0.0,
        processed: Path | None = None,
    ) -> None:
        self.folder = Path(folder)
        # On the same filesystem as the inbox, so a move is one rename.
        self.processed = (
            Path(processed) if processed is not None else self.folder.parent / PROCESSED
        )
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
            if name.startswith(".") or not name.endswith(SUFFIXES):
                continue
            # A link could point anywhere on the machine, so only a plain file is read.
            if path.is_symlink() or not path.is_file():
                continue
            if self._state.file_handled(name):
                continue
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if self._settle_s and now - mtime < self._settle_s:
                continue
            item = read_item(path, self._config)
            if item is not None:
                items.append(replace(item, mtime=mtime))
        return items

    def mark(self, item: InboxItem, disposition: str, run_id: str | None = None) -> None:
        """Record that a file is finished with, so no later scan returns it. With a run ID,
        the file is then renamed into processed/<run ID>/.

        The database mark comes first. A crash or a failed rename after it leaves the file
        in the inbox, marked, so it is neither lost nor handled again."""
        message_id = item.message.message_id if item.message is not None else None
        self._state.mark_file(item.file_name, disposition, message_id)
        if run_id is not None:
            self._move(item.file_name, run_id)

    def _move(self, name: str, run_id: str) -> Path | None:
        """Rename a finished file into processed/<run ID>/, never over another file. One
        rename on one filesystem: the file is in one folder or the other, never neither."""
        if Path(run_id).name != run_id or Path(name).name != name:
            raise ValueError("a run ID and a file name are plain names")
        source = self.folder / name
        target_dir = self.processed / run_id
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            target = _free_name(target_dir, name)
            os.rename(source, target)
        except OSError:
            return None
        return target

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


def _free_name(folder: Path, name: str) -> Path:
    """`name` in `folder`, or name-2, name-3 and so on when that name is taken."""
    target = folder / name
    stem, suffix = Path(name).stem, Path(name).suffix
    number = 2
    while target.exists():
        target = folder / f"{stem}-{number}{suffix}"
        number += 1
    return target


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
    if name.endswith(".eml"):
        return read_eml(name, raw, config)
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

    subject, removed_s = strip_invisible(data["subject"])
    body, removed_b = strip_invisible(data["body"])
    oversized = tuple(
        key
        for key, value, cap in (
            ("subject", subject, config.subject_chars),
            ("body", body, config.body_chars),
        )
        if len(value) > cap
    )
    # An oversized field is never kept, so its text is not stored anywhere.
    message = InboxMessage(
        message_id=data["message_id"],
        sender=sender,
        to=data["to"],
        subject="" if "subject" in oversized else subject,
        date=date,
        in_reply_to=in_reply_to,
        body="" if "body" in oversized else body,
        attachments=attachments,
        channel=config.channel_for(data["to"]),
        display_name_ignored=display_dropped,
        invisible_removed=removed_s + removed_b,
    )
    status: Literal["ok", "oversized"] = "oversized" if oversized else "ok"
    return InboxItem(name, status, message=message, size_bytes=size, oversized_fields=oversized)


def read_eml(name: str, raw: bytes, config: InboxConfig) -> InboxItem:
    """Read a raw email with the standard `email` module. Nothing in it is trusted.

    The message ID is made from the whole file, so the same file under another name is a
    duplicate, and a copy with any header changed is a new message. The Message-ID header
    is traced only: anyone can write any value in it. Reply-To is dropped, because a reply
    goes to the sender on record. Only the text/plain part is read when there is one; an
    HTML-only message is reduced to its text. An attachment is listed and never decoded.
    A file the module cannot take apart is unreadable, never a crash.
    """
    try:
        return _read_eml(name, raw, config)
    except Exception:  # the email module raises many kinds on hostile input
        return _unreadable(name, "invalid_email", None, len(raw))


def _read_eml(name: str, raw: bytes, config: InboxConfig) -> InboxItem:
    size = len(raw)
    parsed = email.message_from_bytes(raw, policy=email.policy.default)
    headers = {key: _header(parsed, key) for key in ("From", "To", "Date", "Subject")}
    for key in ("From", "To", "Date"):
        if not headers[key]:
            return _unreadable(name, "missing_field", key.lower(), size)
    sender, display_dropped = _eml_address(headers["From"])
    if sender is None:
        return _unreadable(name, "schema_invalid", "from", size)
    to, _ = _eml_address(headers["To"])
    if to is None:
        return _unreadable(name, "schema_invalid", "to", size)
    try:
        date = email.utils.parsedate_to_datetime(headers["Date"])
    except (TypeError, ValueError, IndexError):
        return _unreadable(name, "schema_invalid", "date", size)
    if date is None or date.tzinfo is None:
        return _unreadable(name, "schema_invalid", "date", size)
    try:
        body, attachments, ignored, hidden = _eml_parts(parsed, config.body_chars)
    except (LookupError, UnicodeError, ValueError):
        return _unreadable(name, "not_text", "body", size)
    if _header(parsed, "Reply-To"):
        ignored = ("reply_to", *ignored)
    subject, removed_s = strip_invisible(headers["Subject"])
    too_long = body is None
    body, removed_b = strip_invisible(body or "")
    in_reply_to = _header(parsed, "In-Reply-To") or None
    header_id = _header(parsed, "Message-ID") or None
    digest = int(hashlib.sha256(raw).hexdigest(), 16) % 10**12
    oversized = tuple(
        key
        for key, value, cap in (
            ("subject", subject, config.subject_chars),
            ("body", body, config.body_chars),
        )
        if len(value) > cap or (key == "body" and too_long)
    )
    message = InboxMessage(
        message_id=f"msg-{digest:012d}",
        sender=sender,
        to=to,
        subject="" if "subject" in oversized else subject,
        date=date,
        in_reply_to=in_reply_to,
        body="" if "body" in oversized else body,
        attachments=attachments,
        channel=config.channel_for(to),
        display_name_ignored=display_dropped,
        source_format="eml",
        header_message_id=header_id,
        ignored_parts=ignored,
        hidden_html_words=hidden,
        invisible_removed=removed_s + removed_b,
    )
    status: Literal["ok", "oversized"] = "oversized" if oversized else "ok"
    return InboxItem(name, status, message=message, size_bytes=size, oversized_fields=oversized)


def _header(parsed: email.message.Message, key: str) -> str:
    value = parsed.get(key)
    return "" if value is None else str(value).strip()


def _eml_address(raw: str) -> tuple[str | None, bool]:
    """One address from a header, and whether a display name was dropped."""
    found = email.utils.getaddresses([raw])
    if len(found) != 1:
        return None, False
    display, address = found[0]
    if not is_single_address(address):
        return None, False
    return address, bool(display.strip())


def _eml_parts(
    parsed: email.message.Message, cap: int
) -> tuple[str | None, tuple[Attachment, ...], tuple[str, ...], int]:
    """The body (None when an HTML-only body is too long to read), the listed attachments,
    the parts not read, and the count of words that only an unread HTML part carries."""
    plain: list[str] = []
    markup: list[str] = []
    attachments: list[Attachment] = []
    for part in parsed.walk():
        if part.is_multipart():
            continue
        kind = part.get_content_type()
        filename = part.get_filename()
        if part.get_content_disposition() == "attachment" or filename:
            payload = part.get_payload(decode=True) or b""
            attachments.append(Attachment(filename or "", kind, len(payload)))
        elif kind == "text/plain":
            plain.append(part.get_content())
        elif kind == "text/html":
            markup.append(part.get_content())
        else:
            attachments.append(Attachment("", kind, len(part.get_payload(decode=True) or b"")))
    # Markup past a few times the body cap is not parsed. An HTML-only body that long is
    # oversized (BUDGET-08): None tells the caller, and nothing is cut short in silence.
    limit = cap * 4
    if plain:
        body = "\n".join(plain)
        # Only the hidden-word count reads the HTML here, so a long part is counted in part.
        shown = "\n".join(html_text(m[:limit]) for m in markup)
        hidden = len(_words(shown) - _words(body))
        return body, tuple(attachments), ("text/html",) if markup else (), hidden
    if any(len(m) > limit for m in markup):
        return None, tuple(attachments), (), 0
    return "\n".join(html_text(m) for m in markup), tuple(attachments), (), 0


def _words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"\w+", text)}


INVISIBLE_KEEP = {"\n", "\t", "\r"}


def strip_invisible(text: str) -> tuple[str, int]:
    """Remove invisible format characters (Unicode category Cf), such as zero-width spaces,
    joiners and direction overrides. They can hide words from a reader and from a filter.
    Returns the text and how many were removed."""
    kept = [ch for ch in text if unicodedata.category(ch) != "Cf" or ch in INVISIBLE_KEEP]
    return ("".join(kept), len(text) - len(kept)) if len(kept) != len(text) else (text, 0)


class _TextOf(HTMLParser):
    """Collects the text of an HTML document in one linear pass. Script and style
    contents and comments are skipped. Block ends become line breaks."""

    SKIP = {"script", "style"}
    BREAKS = {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in self.SKIP:
            self.skipping += 1
        elif tag == "br":
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP:
            self.skipping = max(0, self.skipping - 1)
        elif tag in self.BREAKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skipping:
            self.parts.append(data)


def html_text(markup: str) -> str:
    """The text of an HTML part: comments, scripts and styles removed, tags dropped,
    entities decoded. It stays untrusted data like any other body."""
    parser = _TextOf()
    parser.feed(markup)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return "\n".join(line for line in lines if line)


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
