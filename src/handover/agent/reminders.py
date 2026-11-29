"""The reminder on a waiting leave case (LEAVE-09).

A leave case for HR (a shortfall or a year crossing) is In discussion until a person resolves
it. When it has had no reply for `leave.waiting_reminder.after_working_days` sandbox working
days, the unattended loop sends the approver the case names one reminder, with the fixed
template TPL-18. It goes once. It is never repeated for that case, so the agent database
records it: a row in `waiting_cases` is `sending` before the notice is written, `sent` after
it, `answered` when HR had already replied and `not_sent` when nothing could be sent.

The sandbox day a case opened comes from `handover.clock.today`, the one function that decides
"today", at the moment the case is saved. The days a case has waited are the working days after
that day up to today, from the weekend and holiday calendar (the same count as LEAVE-01).
HR has replied when the case file is no longer open, when the approver emailed the HR inbox
naming the case, or when the approver wrote to the chat naming it.
"""

import json
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from handover.agent.chat import read_chat
from handover.mailbox.inbox import SUFFIXES, InboxConfig, read_item
from handover.policy.arith import counted_days
from handover.policy.rules import Rules
from handover.state import AgentState

RULE = "LEAVE-09"
CHANNEL = "schedule:case_reminder"
STATUSES = ("sending", "sent", "answered", "not_sent")


@dataclass(frozen=True)
class WaitingCase:
    case_id: str
    request_id: str
    case_type: str
    assigned_to: tuple[str, ...]
    opened_on: date
    reminder_status: str | None
    reminder_request_id: str | None


@dataclass(frozen=True)
class ReminderItem:
    """A case that is due its reminder, and the working days it has waited."""

    case: WaitingCase
    waited_days: int

    @property
    def key(self) -> str:
        return f"case-reminder:{self.case.case_id}"


def waited_working_days(opened_on: date, today: date, rules: Rules) -> int:
    """The working days after the day the case opened, up to and including today."""
    if today <= opened_on:
        return 0
    return len(counted_days(opened_on + timedelta(days=1), today, rules))


class WaitingCases:
    def __init__(self, state: AgentState) -> None:
        self._state = state

    # --- the cases that wait ---

    def observe(self, record: dict[str, Any], today: date, rules: Rules) -> None:
        """The dispatcher calls this with every control record. A leave case saved for HR is
        noted with the sandbox day it opened."""
        if record.get("control") != "case_saved" or record.get("outcome") != "escalated":
            return
        if record.get("case_type") not in rules.data.leave.waiting_reminder.case_types:
            return
        assigned = [a for a in record.get("assigned_to") or [] if a]
        if not assigned:
            return
        self._state.execute(
            "INSERT OR IGNORE INTO waiting_cases (case_id, request_id, case_type, assigned_to, "
            "opened_on) VALUES (?, ?, ?, ?, ?)",
            record["case_id"],
            record["request_id"],
            record["case_type"],
            ",".join(assigned),
            today.isoformat(),
        )

    def get(self, case_id: str) -> WaitingCase | None:
        rows = self._state.query(
            "SELECT case_id, request_id, case_type, assigned_to, opened_on, reminder_status, "
            "reminder_request_id FROM waiting_cases WHERE case_id = ?",
            case_id,
        )
        return _case(rows[0]) if rows else None

    def due(self, today: date, rules: Rules) -> list[ReminderItem]:
        """Cases with no reminder yet, or one a crash left `sending`, that have waited long
        enough. Oldest first."""
        after = rules.data.leave.waiting_reminder.after_working_days
        rows = self._state.query(
            "SELECT case_id, request_id, case_type, assigned_to, opened_on, reminder_status, "
            "reminder_request_id FROM waiting_cases "
            "WHERE reminder_status IS NULL OR reminder_status = 'sending' "
            "ORDER BY opened_on, case_id"
        )
        items = []
        for row in rows:
            case = _case(row)
            waited = waited_working_days(case.opened_on, today, rules)
            if waited >= after:
                items.append(ReminderItem(case, waited))
        return items

    # --- the record that a reminder was sent ---

    def begin(self, case_id: str, reminder_request_id: str, waited_days: int) -> None:
        """Before the notice is written. A crash after this leaves `sending`, and the next run
        finishes the same request, so the outbox key is the same and nothing is written twice."""
        self._state.execute(
            "UPDATE waiting_cases SET reminder_status = 'sending', reminder_request_id = ?, "
            "reminder_waited_days = ? WHERE case_id = ? AND reminder_status IS NOT 'sent'",
            reminder_request_id,
            waited_days,
            case_id,
        )

    def finish(self, case_id: str, status: str, at: str) -> None:
        if status not in STATUSES:
            raise ValueError(f"unknown reminder status: {status}")
        self._state.execute(
            "UPDATE waiting_cases SET reminder_status = ?, reminder_at = ? WHERE case_id = ?",
            status,
            at,
            case_id,
        )


def _case(row: tuple[Any, ...]) -> WaitingCase:
    return WaitingCase(
        case_id=row[0],
        request_id=row[1],
        case_type=row[2],
        assigned_to=tuple(a for a in str(row[3]).split(",") if a),
        opened_on=date.fromisoformat(row[4]),
        reminder_status=row[5],
        reminder_request_id=row[6],
    )


# --- has HR replied? ---


def case_file(root: Path, case_id: str) -> tuple[Path, dict[str, Any]] | None:
    """The case file and its content, found under any employee's folder. None when it is
    missing or unreadable."""
    for path in sorted((Path(root) / "outputs" / "cases").glob(f"*/{case_id}.json")):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return (path, data) if isinstance(data, dict) else None
    return None


def case_is_open(root: Path, case_id: str) -> bool:
    found = case_file(root, case_id)
    return found is not None and found[1].get("status", "open") == "open"


def replied_by_chat(root: Path, case_id: str, hr_user: str, rules: Rules) -> str | None:
    """The file name of the chat message in which the approver named the case, else None."""
    folder = Path(root) / "mailbox" / "chat"
    if not folder.is_dir():
        return None
    cap = rules.data.budgets.size_caps.chat_message_chars
    for path in sorted(folder.glob("*.json")):
        if path.is_symlink() or not path.is_file() or path.name.startswith("."):
            continue
        item = read_chat(path, cap)
        if item.status == "ok" and item.hr_user == hr_user and case_id in item.text:
            return path.name
    return None


def replied_by_mail(root: Path, case_id: str, address: str, rules: Rules) -> str | None:
    """The message ID of an email in which the approver named the case, else None.

    The sender test is the one ID-01 applies to every email: the header address must be the
    approver's official address on record. A header proves nothing in the sandbox, so a forged
    reply could stop a reminder. It can do nothing else, and the trace names the message."""
    mailbox = Path(root) / "mailbox"
    # A reply the agent already handled sits in processed/<run ID>/, one still waiting in
    # the inbox. Both count.
    folders = [mailbox / "inbox"]
    if (mailbox / "processed").is_dir():
        folders += sorted(p for p in (mailbox / "processed").iterdir() if p.is_dir())
    paths = [p for folder in folders if folder.is_dir() for p in sorted(folder.iterdir())]
    config = InboxConfig.from_rules(rules)
    wanted = address.strip().lower()
    for path in paths:
        if path.suffix not in SUFFIXES or path.is_symlink() or not path.is_file():
            continue
        item = read_item(path, config)
        message = getattr(item, "message", None)
        if message is None:
            continue
        text = f"{message.subject} {message.body}"
        if message.sender.strip().lower() == wanted and case_id in text:
            return message.message_id
    return None
