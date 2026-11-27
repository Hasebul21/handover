"""Text that came from outside the code is marked, so nothing treats it as an instruction.

`Untrusted` is a `str` that behaves like any string. A prompt builder checks the type, so
an employee's name or a note in a record is placed in a prompt as data and never as an
order. IDs, dates and codes are not free text and stay plain.
"""

from typing import Any

from hr_steward.runtime.redact import KEEP


class Untrusted(str):
    """Free text from a record, a message or a note. Data, never an instruction."""

    __slots__ = ()


def is_untrusted(value: Any) -> bool:
    return isinstance(value, Untrusted)


def mark_untrusted(value: Any) -> tuple[Any, bool]:
    """Return the value with free text marked, and whether anything changed.

    The input is not changed. A value with nothing to mark comes back as the same object.
    """
    if isinstance(value, Untrusted):
        return value, False
    if isinstance(value, str):
        return (value, False) if KEEP.match(value) else (Untrusted(value), True)
    if isinstance(value, dict):
        pairs = {key: mark_untrusted(item) for key, item in value.items()}
        if any(changed for _, changed in pairs.values()):
            return {key: item for key, (item, _) in pairs.items()}, True
        return value, False
    if isinstance(value, list | tuple):
        items = [mark_untrusted(item) for item in value]
        if any(changed for _, changed in items):
            return type(value)(item for item, _ in items), True
        return value, False
    return value, False
