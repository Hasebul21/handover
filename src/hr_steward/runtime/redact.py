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


def mask_text(text: str) -> str:
    data = text.encode("utf-8")
    return f"[redacted n={len(data)} sha={hashlib.sha256(data).hexdigest()[:8]}]"


def redact(value: Any, keep: frozenset[str] = frozenset()) -> Any:
    """Mask a value for the trace. A string in `keep` is a fixed label written by code, such
    as a member of a reply schema's enum, and is kept as it is."""
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return value if value in keep or KEEP.match(value) else mask_text(value)
    if isinstance(value, dict):
        return {_key(k): redact(v, keep) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v, keep) for v in value]
    return f"[redacted type={type(value).__name__}]"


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
    text = EMAIL.sub(r"\1***@\2", text)
    return NUMBER_RUN.sub(_mask_number, text)


def _mask_number(match: re.Match[str]) -> str:
    run = match.group(0)
    core = run.rstrip(NUMBER_SEPARATORS)
    digits = sum(ch.isdigit() for ch in core)
    if digits < NUMBER_MIN_DIGITS:
        return run
    if all(ISO_DATE.fullmatch(token) for token in core.split()):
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
