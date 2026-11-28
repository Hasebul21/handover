"""The field checks of an information update, decided by code from the rules file.

The model copied the new values from the sender's text. Code checks each field on its own
(INFO-05) and gives it one status:

- `ok`: the value may be written. A mobile number carries its normalised form, so the
  uniqueness check (INFO-03) and the own-number check (INFO-04) compare like with like.
- `held`: the field is not written and the employee is told in a generic notice (INFO-06).
  A value the sender never wrote is held (grounding), and so is an emergency contact with
  a missing part.
- `invalid`: the value fails its format or its length cap (INFO-07).

Only the writable fields can come out of here (INFO-01). The protected fields are never
read from the extraction: a request to change one is an escalation, not a field.
"""

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Literal

from handover.phone import is_valid_bd_mobile, normalise_mobile
from handover.policy.rules import Rules

FIELDS = ("name", "address", "mobile_number", "emergency_contact")
PERSON_NAME = re.compile(r"[^\W\d_]+(?:[ .'\-]+[^\W\d_]+)*\.?")

Status = Literal["ok", "held", "invalid"]


@dataclass(frozen=True)
class FieldCheck:
    field: str
    status: Status
    rule_id: str | None = None
    reason: str | None = None  # a code for the trace: never shown to the sender
    value: Any = None  # the value to write, as the sender wrote it, trimmed
    normalised: str | None = None  # the normalised mobile number, for the number checks


def field_of_path(path: str) -> str | None:
    """The writable field an extraction path belongs to, or None."""
    parts = path.split(".")
    if len(parts) >= 2 and parts[0] == "changes" and parts[1] in FIELDS:
        return parts[1]
    return None


def check_changes(
    changes: dict[str, Any],
    rules: Rules,
    *,
    ungrounded: set[str],
    unsafe: set[str] = frozenset(),  # type: ignore[assignment]
) -> list[FieldCheck]:
    """One check per field the sender asked to change, in the order of the writable fields."""
    info = rules.data.info_update
    writable = [f for f in FIELDS if f in info.writable_fields]
    held_paths = {field_of_path(p) for p in ungrounded} - {None}
    unsafe_fields = {field_of_path(p) for p in unsafe} - {None}
    checks = []
    for name in writable:
        if name in unsafe_fields:
            # The value held a link, an image or markup and was dropped (output hygiene).
            checks.append(FieldCheck(name, "held", "INFO-05", "unsafe_text"))
            continue
        if name in held_paths:
            # The extraction dropped the ungrounded value; the field is still asked for.
            checks.append(FieldCheck(name, "held", "INFO-05", "ungrounded"))
            continue
        value = changes.get(name)
        if value is None:
            continue
        checks.append(_check(name, value, rules))
    return checks


def _check(name: str, value: Any, rules: Rules) -> FieldCheck:
    info = rules.data.info_update
    caps = info.length_caps
    if name == "name":
        return _text_field(name, value, caps.name, person=True)
    if name == "address":
        return _text_field(name, value, caps.address, person=False)
    if name == "mobile_number":
        return _mobile(name, value, rules)
    # emergency_contact: a name and a number, both required (INFO-07), held when one is missing
    if not isinstance(value, dict):
        return FieldCheck(name, "invalid", "INFO-07", "format")
    contact, number = value.get("name"), value.get("mobile_number")
    if not _present(contact) or not _present(number):
        return FieldCheck(name, "held", "INFO-05", "missing_part")
    person = _text_field(name, contact, caps.emergency_contact_name, person=True)
    if person.status != "ok":
        return person
    phone = _mobile(name, number, rules)
    if phone.status != "ok":
        return phone
    return FieldCheck(
        name,
        "ok",
        value={"name": person.value, "mobile_number": phone.value},
        normalised=phone.normalised,
    )


def _present(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _text_field(name: str, value: Any, cap: int, *, person: bool) -> FieldCheck:
    if not isinstance(value, str):
        return FieldCheck(name, "invalid", "INFO-07", "format")
    text = " ".join(value.split())
    if not text:
        return FieldCheck(name, "invalid", "INFO-07", "format")
    if len(text) > cap:
        return FieldCheck(name, "invalid", "INFO-07", "length")
    if any(unicodedata.category(ch) in ("Cc", "Cf") for ch in text):
        return FieldCheck(name, "invalid", "INFO-07", "format")
    if person and PERSON_NAME.fullmatch(text) is None:
        return FieldCheck(name, "invalid", "INFO-07", "format")
    return FieldCheck(name, "ok", value=text)


def _mobile(name: str, value: Any, rules: Rules) -> FieldCheck:
    if not isinstance(value, str) or len(value) > 30:
        return FieldCheck(name, "invalid", "INFO-07", "format")
    norm = rules.data.info_update.mobile_number.normalise
    normalised = normalise_mobile(
        value,
        country_code=norm.default_country_code,
        drop_leading_zero=norm.drop_leading_zero,
    )
    if not is_valid_bd_mobile(normalised):
        return FieldCheck(name, "invalid", "INFO-07", "format")
    return FieldCheck(name, "ok", value=" ".join(value.split()), normalised=normalised)
