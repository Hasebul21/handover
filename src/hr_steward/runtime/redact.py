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
# Repetitions are bounded so a long input cannot make matching quadratic.
EMAIL = re.compile(
    r"\b([A-Za-z0-9])[A-Za-z0-9._%+-]{0,63}@"
    r"([A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,8}\.[A-Za-z]{2,24})"
)
NUMBER_RUN = re.compile(r"(?<![\w-])\+?\d[\d -]{6,24}\d(?!\w)")
MASK_OVERLAP = 128  # text kept past the cap while masking, so a match at the cut is whole
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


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


def mask_inline(text: str) -> str:
    """Mask email addresses and phone-like numbers inside readable text.

    Used for `reason` and `result_summary`, which must stay readable. An email keeps its
    first letter and domain. A number keeps its last 2 digits. Dates are kept.
    """
    text = EMAIL.sub(r"\1***@\2", text)
    return NUMBER_RUN.sub(_mask_number, text)


def _mask_number(match: re.Match[str]) -> str:
    run = match.group(0)
    if ISO_DATE.fullmatch(run):
        return run
    digits = sum(ch.isdigit() for ch in run)
    seen = 0
    out = []
    for ch in run:
        if ch.isdigit():
            seen += 1
            out.append(ch if seen > digits - 2 else "*")
        else:
            out.append(ch)
    return "".join(out)


def readable(text: str, limit: int = 200) -> str:
    """Text that stays readable in the trace: cut, masked inline, then capped."""
    return cap(mask_inline(text[: limit + MASK_OVERLAP]), limit)


def cap(text: str, limit: int = 200) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."
