"""The outbox writer: one JSON file per notice, to a sandbox address only (EFFECT-02).

Nothing leaves the machine: a notice is a file that a person or a test reads. A notice that
fails the recipient check is never written. A file is built under a hidden name and linked
into place, so a reader never sees a half-written file and no file is ever overwritten.
"""

import json
import os
import re
import uuid
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from handover import clock, hygiene
from handover.mailbox.address import domain_of
from handover.runtime.trace import utc_now

KINDS = ("reply", "escalation", "notice")
DHAKA = clock.COMPANY_TZ
NUMBERED = re.compile(r"^\d{8}T\d{6}Z-(\d{4})(?:-.*)?\.json$")
TEMPLATE_ID = re.compile(r"TPL-\d{2}")
EFFECT_RULE = "EFFECT-02"
MAX_TRIES = 1000
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,119}")


class RecipientDenied(ValueError):
    """The recipient is not at an allowed sandbox domain. The notice was not written."""

    rule = EFFECT_RULE

    def __init__(self) -> None:
        super().__init__("the recipient is not at a sandbox domain")


class UnsafeNotice(ValueError):
    """A notice holds a link, an image, markup or a control character. It was not written."""

    rule = "PRIV-02"

    def __init__(self, field: str, kinds: list[str]) -> None:
        super().__init__(f"the {field} holds text a notice cannot carry: {', '.join(kinds)}")
        self.field = field
        self.kinds = kinds


class Outbox:
    def __init__(
        self,
        folder: Path,
        allowed_domains: Iterable[str],
        *,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.folder = Path(folder)
        self._allowed = frozenset(d.lower() for d in allowed_domains)
        self._clock = clock

    @classmethod
    def from_rules(
        cls, rules: Any, root: Path, *, clock: Callable[[], datetime] = utc_now
    ) -> "Outbox":
        recipients = rules.data.recipients
        return cls(Path(root) / recipients.delivery_folder, recipients.allowed_domains, clock=clock)

    def write(
        self,
        *,
        kind: str,
        template_id: str,
        to: str,
        subject: str,
        body: str,
        run_id: str,
        request_id: str,
        in_reply_to: str | None = None,
    ) -> Path:
        """Write one notice and return its path. Raises before writing if anything is wrong."""
        self._check(kind, template_id, subject, body, run_id, request_id, in_reply_to)
        domain = domain_of(to)
        if domain is None or domain not in self._allowed:
            raise RecipientDenied
        moment = self._clock()
        record = {
            "kind": kind,
            "template_id": template_id,
            "to": to,
            "subject": subject,
            "body": body,
            "run_id": run_id,
            "request_id": request_id,
            "in_reply_to": in_reply_to,
            "created_at": moment.astimezone(DHAKA).isoformat(timespec="seconds"),
            "allowlist": {"rule": EFFECT_RULE, "result": "allowed", "matched_domain": domain},
        }
        text = json.dumps(record, indent=2, ensure_ascii=False) + "\n"
        stamp = moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
        self.folder.mkdir(parents=True, exist_ok=True)
        return self._place(stamp, text)

    def write_once(
        self,
        *,
        key: str,
        kind: str,
        template_id: str,
        to: str,
        subject: str,
        body: str,
        run_id: str,
        request_id: str,
        in_reply_to: str | None = None,
    ) -> tuple[Path, bool]:
        """Write one notice under a fixed name made from `key`, at most once.

        Returns the path and True when this call wrote it. When a file with the key exists,
        nothing is written and the existing path comes back with False. A request that a
        crash cut short and that runs again therefore never sends a second notice.
        """
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise ValueError("the key must be a short name of letters, digits and dashes")
        self._check(kind, template_id, subject, body, run_id, request_id, in_reply_to)
        domain = domain_of(to)
        if domain is None or domain not in self._allowed:
            raise RecipientDenied
        final = self.folder / f"{key}.json"
        if final.exists():
            return self._same_notice(final, to, template_id, request_id), False
        moment = self._clock()
        record = {
            "kind": kind,
            "template_id": template_id,
            "to": to,
            "subject": subject,
            "body": body,
            "run_id": run_id,
            "request_id": request_id,
            "in_reply_to": in_reply_to,
            "created_at": moment.astimezone(DHAKA).isoformat(timespec="seconds"),
            "allowlist": {"rule": EFFECT_RULE, "result": "allowed", "matched_domain": domain},
        }
        text = json.dumps(record, indent=2, ensure_ascii=False) + "\n"
        self.folder.mkdir(parents=True, exist_ok=True)
        hidden = self.folder / f".{key}-{uuid.uuid4().hex[:12]}.tmp"
        with hidden.open("x", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(hidden, final)
        except FileExistsError:
            return self._same_notice(final, to, template_id, request_id), False
        finally:
            hidden.unlink(missing_ok=True)
        return final, True

    @staticmethod
    def _same_notice(path: Path, to: str, template_id: str, request_id: str) -> Path:
        """The existing file under a key, when it is the same notice. Otherwise refuse."""
        first = json.loads(path.read_text(encoding="utf-8"))
        same = (first.get("to"), first.get("template_id"), first.get("request_id"))
        if same != (to, template_id, request_id):
            raise FileExistsError("a different notice already holds this key")
        return path

    def _check(
        self,
        kind: str,
        template_id: str,
        subject: str,
        body: str,
        run_id: str,
        request_id: str,
        in_reply_to: str | None,
    ) -> None:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {', '.join(KINDS)}")
        if not isinstance(template_id, str) or not TEMPLATE_ID.fullmatch(template_id):
            raise ValueError("template_id must be a template ID such as TPL-01")
        for name, value in (
            ("subject", subject),
            ("body", body),
            ("run_id", run_id),
            ("request_id", request_id),
        ):
            if not isinstance(value, str):
                raise ValueError(f"{name} must be text")
        if in_reply_to is not None and not isinstance(in_reply_to, str):
            raise ValueError("in_reply_to must be a message ID or None")
        # The last check before a notice becomes a file: a body may hold line breaks, nothing
        # else may hold a link, an image, markup or a control character.
        for name, value, allow in (("subject", subject, ""), ("body", body, "\n")):
            kinds = hygiene.problems(value, allow_controls=allow)
            if kinds:
                raise UnsafeNotice(name, kinds)

    def _next_number(self) -> int:
        used = [int(m.group(1)) for name in os.listdir(self.folder) if (m := NUMBERED.match(name))]
        return max(used, default=0) + 1

    def _place(self, stamp: str, text: str) -> Path:
        """Write the text under a hidden name, then link it to the first free number."""
        hidden = self.folder / f".{stamp}-{uuid.uuid4().hex[:12]}.tmp"
        with hidden.open("x", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            for _ in range(MAX_TRIES):
                final = self.folder / f"{stamp}-{self._next_number():04d}.json"
                try:
                    os.link(hidden, final)
                except FileExistsError:
                    continue
                return final
            raise RuntimeError("no free outbox file number")
        finally:
            hidden.unlink(missing_ok=True)
