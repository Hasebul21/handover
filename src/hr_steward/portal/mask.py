"""Masking for every portal response (PRIV-01, decision 30).

The page functions already show masked values. `scrub` runs once more on every response
before it leaves the server: it drops keys that hold a file path, masks any phone-like
number to its last 2 digits, masks text that looks like a key or a token, and hides any
file path, including one under a hidden folder. Official email addresses stay, because the
directory shows them.
"""

import re
from typing import Any

from hr_steward.runtime.redact import SECRET, SECRET_MASK, mask_inline, mask_numbers

PATH_KEYS = frozenset(
    {"path", "file", "file_name", "file_path", "case_file", "trace_path", "md_path", "csv_path"}
)
PATH_HIDDEN = "[path hidden]"
ABSOLUTE_PATH = re.compile(
    r"(?<![\w.:/-])(?:/(?:Users|home|private|var|tmp|etc|opt|root|Volumes|mnt|srv)/|~/"
    r"|[A-Za-z]:\\)[^\s\"'<>]*"
)
RELATIVE_PATH = re.compile(r"(?<![\w/.-])(?:outputs|traces|mailbox|data|config|rules)/[^\s\"'<>]*")
# Any path under a hidden folder, one whose name starts with a dot, such as `.git/`.
HIDDEN_PATH = re.compile(r"(?<![\w/.-])\.[A-Za-z][\w.-]*/[^\s\"'<>]*")
NAME_FIELDS = frozenset({"full_name", "emergency_contact_name"})
NUMBER_FIELDS = frozenset({"mobile_number", "emergency_contact_mobile_number"})


def mask_mobile(value: str | None) -> str | None:
    if value is None:
        return None
    masked = mask_numbers(value)
    return masked if masked != value else "*" * max(len(value) - 2, 0) + value[-2:]


def mask_name(value: str | None) -> str | None:
    """A name shows first letters only (decision 12)."""
    if not value:
        return value
    return " ".join(f"{part[0]}." for part in value.split())


def mask_field(field: str, value: str | None) -> str | None:
    """A personal field value as the portal may show it."""
    if value is None:
        return None
    if field in NUMBER_FIELDS:
        return mask_mobile(value)
    if field in NAME_FIELDS:
        return mask_name(value)
    if field == "address":
        return f"[address, {len(value)} characters]"
    return mask_inline(value)


def scrub_text(text: str) -> str:
    text = SECRET.sub(SECRET_MASK, text)
    text = ABSOLUTE_PATH.sub(PATH_HIDDEN, text)
    text = RELATIVE_PATH.sub(PATH_HIDDEN, text)
    text = HIDDEN_PATH.sub(PATH_HIDDEN, text)
    return mask_numbers(text)


def scrub(value: Any, *, hide: tuple[str, ...] = ()) -> Any:
    """A copy with no file path, no unmasked phone number and no key. `hide` lists more
    strings to cut out, such as the workspace folder."""
    if isinstance(value, dict):
        return {
            k: scrub(v, hide=hide)
            for k, v in value.items()
            if not (isinstance(k, str) and (k in PATH_KEYS or k.endswith("_path")))
        }
    if isinstance(value, list | tuple):
        return [scrub(v, hide=hide) for v in value]
    if isinstance(value, str):
        for text in hide:
            if text:
                value = value.replace(text, PATH_HIDDEN)
        return scrub_text(value)
    return value
