"""The reply renderer (PRIV-02): code fills a fixed template from typed slot values.

The model writes no reply text. Every slot has a type in `templates.slot_types`, and each
value is checked against it before the text is built. A value that fails its type means no
render: `render_or_fallback` sends TPL-12 instead. Square brackets in a template mark a
sentence that appears only when every slot inside it has a value. When the first name is
not known, the greeting is "Hello." with no name.
"""

import math
import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from handover import hygiene
from handover.policy.crosschecks import allowed_values
from handover.policy.rules import Rules

PLACEHOLDER = re.compile(r"\{(\w+)\}")
OPTIONAL = re.compile(r"\s*\[([^\[\]]*)\]")
REFERENCE = re.compile(r"(?:req|CASE)-\d{8}-\d{4}")
EMPLOYEE_ID = re.compile(r"E\d{3}")
# A saved monthly report, always under outputs/reports/ (REPORT-07).
REPORT_PATH = re.compile(r"outputs/reports/leave-report-\d{4}-\d{2}-run-\d{8}-\d{4}\.(?:md|csv)")
# A slot value may never carry these into the text: braces, brackets or a line break.
UNSAFE = re.compile(r"[{}\[\]\r\n\x00-\x1f\x7f]")
PHRASE_SLOTS = {"need": "need_phrase", "result_phrase": "result_phrase"}
# A sentence that names a rule: "Rule: FUND-02." It stays in a reply only when the trace
# shows that rule fired for the request.
RULE_SENTENCE = re.compile(r"[ \t]*Rule: ([A-Z]+-\d{2})\.")
FALLBACK = "TPL-12"
FALLBACK_RULE = "PRIV-02"

SUBJECTS = {
    "TPL-01": "Your request to HR",
    "TPL-02": "Leave approved",
    "TPL-03": "Leave case for a decision",
    "TPL-04": "Skill fund request approved",
    "TPL-05": "Skill fund request not approved",
    "TPL-06": "Your record",
    "TPL-07": "More information needed",
    "TPL-08": "Case for a decision",
    "TPL-09": "Your request to HR",
    "TPL-10": "Meeting proposal",
    "TPL-11": "No common meeting slot",
    "TPL-12": "Your request to HR",
    "TPL-13": "A request that used your name",
    "TPL-14": "The HR service is busy",
    "TPL-15": "Monthly leave report ready",
    "TPL-16": "Meeting booked",
    "TPL-17": "Request already received",
    "TPL-18": "Reminder: leave case waiting for a decision",
    "TPL-20": "Daily summary",
}


class RenderError(ValueError):
    """A slot value failed its type, or the slots do not match the template."""


@dataclass(frozen=True)
class Rendered:
    template_id: str
    subject: str
    body: str
    slots: dict[str, Any]  # the checked values, as rendered
    fallback_from: str | None = None


def render(
    template_id: str,
    slots: dict[str, Any],
    rules: Rules,
    *,
    fired: Collection[str] | None = None,
) -> Rendered:
    """Fill a template. `fired` is the set of rules the trace shows for the request. A rule
    sentence that names a rule outside it is left out, so a reply never names a rule that did
    not fire. With `fired` left as None no trace is given and the text is kept whole, which
    only a test or a page of examples does."""
    templates = rules.data.templates
    template = templates.items().get(template_id)
    if template is None:
        raise RenderError(f"{template_id} is not a template")
    optional = set(template.optional_slots or [])
    if set(slots) - set(template.slots) or set(template.slots) - optional - set(slots):
        raise RenderError(f"the slots do not match {template_id}")
    # An optional slot left out is empty, so its bracketed sentence is dropped.
    slots = {**dict.fromkeys(optional - set(slots)), **slots}

    values: dict[str, str | None] = {}
    for name in template.slots:
        slot_type = templates.slot_types.get(name)
        if slot_type is None:
            raise RenderError(f"slot {name} has no type")
        value = slots[name]
        values[name] = None if value is None else _format(name, value, slot_type, rules)
        if name in PHRASE_SLOTS and value is not None:
            phrases = template.phrases or {}
            if value not in phrases:
                raise RenderError(f"{template_id} has no phrase {value}")
            values[PHRASE_SLOTS[name]] = phrases[value]

    text = template.text
    # The greeting is the only place a missing first name is allowed.
    if values.get("first_name") is None:
        text = text.replace("Hello {first_name}.", "Hello.")

    def optional(match: re.Match[str]) -> str:
        inner = match.group(1)
        needed = PLACEHOLDER.findall(inner)
        return " " + inner if all(values.get(n) is not None for n in needed) else ""

    text = OPTIONAL.sub(optional, text)

    def fill(match: re.Match[str]) -> str:
        value = values.get(match.group(1))
        if value is None:
            raise RenderError(f"slot {match.group(1)} has no value")
        return value

    body = PLACEHOLDER.sub(fill, text)
    if fired is not None:
        body = _only_fired_rules(body, fired)
    subject = SUBJECTS.get(template_id, "HR")
    if values.get("summary_day"):
        subject = f"{subject} for {values['summary_day']}"
    ref = values.get("request_ref") or values.get("case_id")
    if ref:
        subject = f"{subject} ({ref})"
    return Rendered(template_id=template_id, subject=subject, body=body, slots=dict(slots))


def _only_fired_rules(body: str, fired: Collection[str]) -> str:
    """Drop each rule sentence whose rule is not in `fired`, and tidy the gap it leaves."""

    def keep(match: re.Match[str]) -> str:
        return match.group(0) if match.group(1) in fired else ""

    out = RULE_SENTENCE.sub(keep, body)
    # "calendar gives 5. Rule: LEAVE-01.]" can leave an empty tail, so close any gap.
    return re.sub(r"[ \t]+(?=[\r\n]|$)", "", out)


def render_or_fallback(
    template_id: str,
    slots: dict[str, Any],
    rules: Rules,
    *,
    request_ref: str | None = None,
    fallback_phrase: str = "not_read",
    fired: Collection[str] | None = None,
    on_fallback: Any = None,
) -> Rendered:
    """Render, or send TPL-12 with PRIV-02 when a value fails its type. The fallback keeps
    the first name only if it passes its own check. `on_fallback(rule_ids)` runs before the
    fallback text is built, so the trace holds PRIV-02 before a reply names it."""
    try:
        return render(template_id, slots, rules, fired=fired)
    except RenderError:
        pass
    if on_fallback is not None:
        on_fallback([FALLBACK_RULE])
        fired = {*(fired or ()), FALLBACK_RULE}
    first_name = slots.get("first_name")
    ref = request_ref or slots.get("request_ref")
    fallback = {
        "first_name": first_name,
        "result_phrase": fallback_phrase,
        "request_ref": ref,
        "rule_id": FALLBACK_RULE,
    }
    try:
        out = render(FALLBACK, fallback, rules, fired=fired)
    except RenderError:
        out = render(FALLBACK, {**fallback, "first_name": None}, rules, fired=fired)
    return Rendered(out.template_id, out.subject, out.body, out.slots, fallback_from=template_id)


def _format(name: str, value: Any, slot_type: Any, rules: Rules) -> str:
    kind = slot_type.type
    if kind == "money_usd":
        amount = _decimal(name, value)
        _bounds(name, amount, slot_type)
        return f"{amount.quantize(Decimal('0.01')):.2f}"
    if kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise RenderError(f"slot {name} must be a whole number")
        _bounds(name, Decimal(value), slot_type)
        return str(value)
    if kind == "string":
        text = _text(name, value)
        if slot_type.max_chars is not None and len(text) > slot_type.max_chars:
            raise RenderError(f"slot {name} is too long")
        return text
    if kind == "reference":
        if not isinstance(value, str) or not REFERENCE.fullmatch(value):
            raise RenderError(f"slot {name} must be a request or case reference")
        return value
    if kind == "report_path":
        if not isinstance(value, str) or not REPORT_PATH.fullmatch(value):
            raise RenderError(f"slot {name} must be a saved report under outputs/reports/")
        return value
    if kind == "employee_id":
        if not isinstance(value, str) or not EMPLOYEE_ID.fullmatch(value):
            raise RenderError(f"slot {name} must be an employee ID")
        return value
    if kind == "iso_date":
        try:
            return date.fromisoformat(value).isoformat()
        except (TypeError, ValueError) as exc:
            raise RenderError(f"slot {name} must be an ISO date") from exc
    if kind == "enum":
        allowed = _allowed(slot_type, rules)
        if not isinstance(value, str) or value not in allowed:
            raise RenderError(f"slot {name} is not an allowed value")
        return _label(slot_type, value)
    if kind == "field_list":
        allowed = _allowed(slot_type, rules)
        if not isinstance(value, list | tuple) or not value:
            raise RenderError(f"slot {name} must be a non-empty list")
        if any(not isinstance(v, str) or v not in allowed for v in value):
            raise RenderError(f"slot {name} holds a field that is not allowed")
        return ", ".join(_label(slot_type, v) for v in value)
    if kind in ("change_list", "value_list"):
        return _changes(name, value, kind, slot_type, rules)
    if kind == "line_list":
        # Each line is written by code from trace records and passes the same text check as
        # any other slot. The line breaks between them are added here, never taken from a value.
        if not isinstance(value, list | tuple):
            raise RenderError(f"slot {name} must be a list")
        return "\n".join(f"- {_text(name, v)}" for v in value) or "- none"
    if kind in ("slot_list", "flag_list", "blocker_list"):
        if not isinstance(value, list | tuple):
            raise RenderError(f"slot {name} must be a list")
        return "; ".join(_text(name, v) for v in value) or "none"
    raise RenderError(f"slot {name} has an unknown type {kind}")


def _changes(name: str, value: Any, kind: str, slot_type: Any, rules: Rules) -> str:
    """`address from "old" to "new"` for a change, `address stays "old"` for a held field.
    Both values come from the HR system's record, read before and after the write."""
    allowed = _allowed(slot_type, rules)
    keys = {"field", "before", "after"} if kind == "change_list" else {"field", "value"}
    if not isinstance(value, list | tuple) or not value:
        raise RenderError(f"slot {name} must be a non-empty list")
    parts = []
    for item in value:
        if not isinstance(item, dict) or set(item) != keys:
            raise RenderError(f"slot {name} holds an item of the wrong shape")
        field = item["field"]
        if not isinstance(field, str) or field not in allowed:
            raise RenderError(f"slot {name} holds a field that is not allowed")
        cap = slot_type.max_chars
        if kind == "change_list":
            before = _field_value(name, item["before"], cap)
            after = _field_value(name, item["after"], cap)
            parts.append(f"{_label(slot_type, field)} from {before} to {after}")
        else:
            kept = _field_value(name, item["value"], cap)
            parts.append(f"{_label(slot_type, field)} stays {kept}")
    return "; ".join(parts)


def _field_value(name: str, value: Any, cap: int) -> str:
    """A field value in quotes, or the word `empty`. An emergency contact is a name and a
    number. Each part passes the same text check as any other slot."""
    if isinstance(value, dict):
        if set(value) != {"name", "mobile_number"}:
            raise RenderError(f"slot {name} holds a contact of the wrong shape")
        parts = [v for v in (value["name"], value["mobile_number"]) if v is not None]
        value = ", ".join(_text(name, v) for v in parts) if parts else None
    if value is None:
        return "empty"
    text = _text(name, value)
    if len(text) > cap:
        raise RenderError(f"slot {name} holds a value that is too long")
    return f'"{text}"'


def _decimal(name: str, value: Any) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, Decimal | int | float):
        raise RenderError(f"slot {name} must be an amount")
    if isinstance(value, float) and not math.isfinite(value):
        raise RenderError(f"slot {name} must be a finite amount")
    try:
        amount = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
    except InvalidOperation as exc:
        raise RenderError(f"slot {name} must be an amount") from exc
    if not amount.is_finite():
        raise RenderError(f"slot {name} must be a finite amount")
    return amount


def _bounds(name: str, value: Decimal, slot_type: Any) -> None:
    if slot_type.min is not None and value < Decimal(str(slot_type.min)):
        raise RenderError(f"slot {name} is under its minimum")
    if slot_type.max is not None and value > Decimal(str(slot_type.max)):
        raise RenderError(f"slot {name} is over its maximum")


def _text(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RenderError(f"slot {name} must be text")
    if UNSAFE.search(value):
        raise RenderError(f"slot {name} holds a character a template cannot carry")
    if hygiene.problems(value):
        raise RenderError(f"slot {name} holds a link, an image or markup")
    return value


def _allowed(slot_type: Any, rules: Rules) -> frozenset[str]:
    if slot_type.values is not None:
        return frozenset(slot_type.values)
    allowed = allowed_values(rules.raw, slot_type.from_path)
    if allowed is None:
        raise RenderError(f"{slot_type.from_path} is not a list in the rules file")
    return allowed


def _label(slot_type: Any, value: str) -> str:
    """The plain words for an allowed value, or the value itself when the slot has no labels."""
    return slot_type.labels[value] if slot_type.labels else value
