"""Masking before every trace write. This is the conservative first version.

It keeps only values that cannot identify a person: numbers, booleans, IDs, dates, rule
and template IDs and currency codes. Every other string becomes its length and a short
hash. Keys that do not look like code field names are hashed too. The full masking table
(names to first letters, emails to first letter and domain) replaces this later.
"""

import hashlib
import re
from typing import Any

KEEP = re.compile(
    r"^(?:"
    r"E\d{3}"  # employee ID
    r"|(?:run|req|CASE)-\d{8}-\d{4}"  # run, request and case IDs
    r"|(?:c|o|msg)-\d{4,}"  # call, observation and message IDs
    r"|[A-Z]+-\d{2}"  # rule and template IDs, such as FUND-01 and TPL-05
    r"|[A-Z]{3}"  # currency code
    r"|\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?"  # date
    r")$"
)
FIELD_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,40}$")


def mask_text(text: str) -> str:
    data = text.encode("utf-8")
    return f"[redacted n={len(data)} sha={hashlib.sha256(data).hexdigest()[:8]}]"


def redact(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return value if KEEP.match(value) else mask_text(value)
    if isinstance(value, dict):
        return {_key(k): redact(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    return f"[redacted type={type(value).__name__}]"


def safe_name(text: str) -> str:
    """Keep a tool or field name that looks like code. Mask anything else the model wrote."""
    return text if FIELD_NAME.match(text) else mask_text(text)


def _key(key: Any) -> str:
    return safe_name(str(key))


def cap(text: str, limit: int = 200) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."
