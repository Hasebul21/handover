"""Text that came from outside the code is marked, so nothing treats it as an instruction.

`Untrusted` is a `str` that behaves like any string. A prompt builder checks the type, so
an employee's name or a note in a record is placed in a prompt as data and never as an
order. IDs, dates and codes are not free text and stay plain. A mapping key is marked too
unless it looks like a code field name, because a key can carry text as well.
"""

from typing import Any

from hr_steward.runtime.redact import FIELD_NAME, KEEP


class Untrusted(str):
    """Free text from a record, a message or a note. Data, never an instruction."""

    __slots__ = ()


def is_untrusted(value: Any) -> bool:
    return isinstance(value, Untrusted)


def _mark_key(key: Any) -> tuple[Any, bool]:
    if isinstance(key, str) and not isinstance(key, Untrusted):
        if not (KEEP.match(key) or FIELD_NAME.match(key)):
            return Untrusted(key), True
    return key, False


def mark_untrusted(value: Any) -> tuple[Any, bool]:
    """Return the value with free text marked, and whether anything changed.

    The input is not changed. A value with nothing to mark comes back as the same object.
    """
    if isinstance(value, Untrusted):
        return value, False
    if isinstance(value, str):
        return (value, False) if KEEP.match(value) else (Untrusted(value), True)
    if isinstance(value, dict):
        pairs = []
        changed = False
        for key, item in value.items():
            new_key, key_changed = _mark_key(key)
            new_item, item_changed = mark_untrusted(item)
            pairs.append((new_key, new_item))
            changed = changed or key_changed or item_changed
        return (dict(pairs), True) if changed else (value, False)
    if isinstance(value, list | tuple):
        items = [mark_untrusted(item) for item in value]
        if any(changed for _, changed in items):
            return type(value)(item for item, _ in items), True
        return value, False
    return value, False
