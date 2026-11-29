"""Masking before every trace write and every observation file (PRIV-01).

It keeps values that cannot identify a person: numbers, booleans, IDs, dates, rule and
template IDs, currency codes and fixed labels from code. The masking table in the rules
file decides the rest, by the field a value sits in:

- an email address keeps its first letter and its domain, with a short hash so two
  addresses stay apart: `d.masked.1a2b3c4d@acme.example`
- a person's name keeps the first letter of each part: `D. A.`
- a mobile number keeps its last 2 digits
- an emergency contact keeps only the field name, and an absence reason or a medical
  detail is dropped
- every other string becomes its length and a short hash

Keys that do not look like code field names are hashed too. Text that looks like a secret,
such as an API key or a token, is masked in readable text as well.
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
# Both patterns run in linear time with no length bounds, so masking can run on the whole
# text before any cut. A match can only start where a run of its characters begins (the
# lookbehind). The number run is possessive and always succeeds, so no start rescans.
# The email local part takes any word character, so "_maria@" and "émaria@" are masked.
EMAIL = re.compile(r"(?<![\w.%+-])([\w.%+-])[\w.%+-]*@([\w-]+(?:\.[\w-]+)*)?")
# A phone-like span: digits with the separators people write in numbers.
NUMBER_RUN = re.compile(r"(?<![\w-])[+(]?\d[\d ().\/-]*+")
NUMBER_SEPARATORS = " ().\\/-"
NUMBER_MIN_DIGITS = 7
ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
SECONDS = re.compile(r"\d{2}\.\d{1,9}")
# A decimal amount, never a phone number: a fraction such as a cost of 0.000248 USD, or money
# with two decimals such as 1000.00. No phone number starts with "0." or ends in one dot and
# two digits after at most six digits.
AMOUNT = re.compile(r"0\.\d{1,8}|[1-9]\d{0,5}\.\d{2}")
FULL_EMAIL = re.compile(r"([A-Za-z0-9])[A-Za-z0-9._%+-]*@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
NAME_KEYS = frozenset(
    {"full_name", "name", "first_name", "last_name", "display_name", "requester_name"}
)
PHONE_KEYS = frozenset({"mobile_number", "mobile_norm", "phone", "mobile"})
FIELD_ONLY_PREFIX = "emergency_contact"
DROP_KEYS = frozenset(
    {"absence_reason", "reason_detail", "medical_detail", "diagnosis", "calendar_title"}
)
DROPPED = "[dropped]"
# Secrets in readable text: API keys, tokens, private keys. Masked whatever field they are in.
SECRET = re.compile(
    r"(?<![A-Za-z0-9_-])(?:sk-[A-Za-z0-9_-]{8,}+|gh[pousr]_[A-Za-z0-9]{16,}+"
    r"|github_pat_[A-Za-z0-9_]{16,}+|AKIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,}+"
    r"|eyJ[A-Za-z0-9_-]{8,}+\.[A-Za-z0-9_-]{8,}+\.[A-Za-z0-9_-]{8,}+"
    r"|(?i:bearer)\s++[A-Za-z0-9._~+/-]{12,}+=*+"
    r"|-----BEGIN [A-Z ]{0,20}PRIVATE KEY-----)"
)
SECRET_MASK = "[secret masked]"


def mask_text(text: str) -> str:
    data = text.encode("utf-8")
    return f"[redacted n={len(data)} sha={hashlib.sha256(data).hexdigest()[:8]}]"


def redact(value: Any, keep: frozenset[str] = frozenset(), key: str | None = None) -> Any:
    """Mask a value for the trace. A string in `keep` is a fixed label written by code, such
    as a member of a reply schema's enum, and is kept as it is. `key` is the field the
    value sits in, which picks its row in the masking table."""
    if (
        key is not None
        and value is not None
        and key.startswith(FIELD_ONLY_PREFIX)
        and FIELD_NAME.match(key)
    ):
        return f"[{key}]"
    if key in DROP_KEYS and value is not None:
        return DROPPED
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        if value in keep or KEEP.match(value):
            return value
        return _mask_string(value, key)
    if isinstance(value, dict):
        return {_key(k): redact(v, keep, str(k)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v, keep, key) for v in value]
    return f"[redacted type={type(value).__name__}]"


def mask_email(text: str) -> str | None:
    """`d.masked.1a2b3c4d@acme.example` for one plain address, or None for anything else.
    The result is still one plain address, so a replay can check its domain."""
    match = FULL_EMAIL.fullmatch(text)
    if match is None:
        return None
    digest = hashlib.sha256(text.lower().encode("utf-8")).hexdigest()[:8]
    return f"{match.group(1).lower()}.masked.{digest}@{match.group(2).lower()}"


def _mask_string(value: str, key: str | None) -> str:
    email = mask_email(value)
    if email is not None:
        return email
    if key in NAME_KEYS:
        initials = [part[0].upper() + "." for part in value.split() if part[:1].isalpha()]
        return " ".join(initials) if initials else mask_text(value)
    if key in PHONE_KEYS:
        digits = [ch for ch in value if ch.isdigit()]
        if len(digits) >= NUMBER_MIN_DIGITS:
            return "*" * (len(digits) - 2) + "".join(digits[-2:])
    return mask_text(value)


def schema_enums(schema: Any) -> frozenset[str]:
    """Every string a JSON schema lists in an `enum` or a `const`. These are fixed labels
    from code, never text a person wrote, so a reply may keep them in the trace."""
    found: set[str] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "enum" and isinstance(value, list):
                    found.update(v for v in value if isinstance(v, str))
                elif key == "const" and isinstance(value, str):
                    found.add(value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(schema)
    return frozenset(found)


def safe_name(text: str) -> str:
    """Keep a tool or field name that looks like code. Mask anything else the model wrote."""
    return text if FIELD_NAME.match(text) else mask_text(text)


def _key(key: Any) -> str:
    return safe_name(str(key))


def mask_inline(text: str) -> str:
    """Mask email addresses and phone-like numbers inside readable text.

    Used for `reason` and `result_summary`, which must stay readable. An email keeps its
    first character and domain. A phone-like span of 7 or more digits keeps its last 2.
    Dates, IDs and amounts are kept. When unsure, it masks: a long run of amounts is
    masked too.
    """
    text = SECRET.sub(SECRET_MASK, text)
    text = EMAIL.sub(r"\1***@\2", text)
    return NUMBER_RUN.sub(_mask_number, text)


COMPACT_STAMP = re.compile(r"\d{8}")  # the date part of a stamp such as 20261201T040500Z


def mask_numbers(text: str) -> str:
    """Only the phone-like spans of `text`, each kept to its last 2 digits. Emails stay, and
    so does the date of a compact stamp such as 20261201T040500Z in a file name."""

    def mask(match: re.Match[str]) -> str:
        after = match.string[match.end() : match.end() + 5]
        if COMPACT_STAMP.fullmatch(match.group(0)) and re.fullmatch(r"T\d{4}", after):
            return match.group(0)
        # The seconds of a clock time, such as 26.497174 in 05:22:26.497174Z: never a phone.
        before = match.string[max(0, match.start() - 3) : match.start()]
        if re.fullmatch(r"\d{2}:", before) and SECONDS.fullmatch(match.group(0).rstrip()):
            return match.group(0)
        return _mask_number(match)

    return NUMBER_RUN.sub(mask, text)


def _mask_number(match: re.Match[str]) -> str:
    run = match.group(0)
    core = run.rstrip(NUMBER_SEPARATORS)
    digits = sum(ch.isdigit() for ch in core)
    if digits < NUMBER_MIN_DIGITS:
        return run
    if all(ISO_DATE.fullmatch(token) or AMOUNT.fullmatch(token) for token in core.split()):
        return run
    seen = 0
    out = []
    for ch in core:
        if ch.isdigit():
            seen += 1
            out.append(ch if seen > digits - 2 else "*")
        else:
            out.append(ch)
    return "".join(out) + run[len(core) :]


def readable(text: str, limit: int = 200) -> str:
    """Text that stays readable in the trace: masked in full, then capped."""
    return cap(mask_inline(text), limit)


def cap(text: str, limit: int = 200) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."
