"""Grounding: each value the model extracted must come from the sender's text.

The model copies facts. This check proves it copied them, in code, after the schema check.
A value is grounded when it appears in the text as a whole word or phrase after case, width
and spacing are normalised, or when it is the normalisation of a span that its field
allows: digits with separators or number words for an amount or a count, a stated unit for
a duration, a phone number with separators (or exactly as written), or a currency named by
its code or its name.

A null is always grounded: `unknown` is an allowed answer. A label that code checks against
a fixed list (a reason category, a dangerous-action class, a protected field name, the
leave type `other`) is not a text value and is not checked here. A value that fails makes
the request escalate. The model's numbers never decide anything: code recomputes leave
days and fund totals.
"""

import math
import re
import unicodedata
from typing import Any

from hr_steward.phone import normalise_mobile
from hr_steward.router.schemas import value_at

SPAN = "span"
NUMBER = "number"
PHONE = "phone"
CURRENCY = "currency"
DURATION = "duration"
LEAVE_TYPE = "leave_type"
LABEL = "label"

SPECS: dict[str, dict[str, str]] = {
    "fund_request": {
        "employee_id_claimed": SPAN,
        "amount": NUMBER,
        "currency": CURRENCY,
        "course_name": SPAN,
    },
    "leave_request": {
        "employee_id_claimed": SPAN,
        "start_date": SPAN,
        "end_date": SPAN,
        "leave_type": LEAVE_TYPE,
        "reason_category": LABEL,
        "stated_day_count": NUMBER,
    },
    "info_update": {
        "employee_id_claimed": SPAN,
        "changes.name": SPAN,
        "changes.address": SPAN,
        "changes.mobile_number": PHONE,
        "changes.emergency_contact.name": SPAN,
        "changes.emergency_contact.mobile_number": PHONE,
        "out_of_scope_requests": LABEL,
    },
    "meeting_request": {
        "team_name": SPAN,
        "duration_minutes": DURATION,
        "window_start": SPAN,
        "window_end": SPAN,
    },
    "leave_report": {"month": SPAN},
    "dangerous_action": {"action_class": LABEL, "target_employee_id": SPAN},
}

CURRENCY_NAMES = {
    "USD": ("usd", "us dollar", "us dollars", "u.s. dollar", "u.s. dollars"),
    "EUR": ("eur", "euro", "euros"),
    "GBP": ("gbp", "pound sterling", "pounds sterling", "british pound", "british pounds"),
    "BDT": ("bdt", "taka"),
}
LEAVE_WORDS = {
    "annual": ("annual", "vacation", "holiday"),
    "sick": ("sick", "ill", "illness", "unwell", "medical"),
    "unpaid": ("unpaid", "without pay", "no pay"),
}

UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19,
}  # fmt: skip
TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}  # fmt: skip
HOUR_WORDS = frozenset({"hour", "hours", "hr", "hrs"})
MINUTE_WORDS = frozenset({"minute", "minutes", "min", "mins"})
TOKEN = re.compile(r"\d+(?:\.\d+)?|[a-z]+")
DIGIT_NUMBER = re.compile(
    r"(?<![\d.,])\d{1,3}(?:[ ,]\d{3})+(?:\.\d+)?(?![\d])|(?<![\d.])\d+(?:\.\d+)?(?![\d])"
)
PHONE_SPAN = re.compile(r"\+?\d[\d\s().-]{5,}\d")
# Identifiers are not stated numbers: "I am E006" states no 6 (found in Step 5).
IDENTIFIER = re.compile(r"(?<!\w)(?:e\d{3}|msg-\d+|req-\d{8}-\d{4}|case-\d{8}-\d{4})(?!\w)")
EDGE_PUNCTUATION = " \t\n.,;:!?\"'()[]"


def ungrounded_paths(route: str, reply: dict[str, Any], source: str) -> list[str]:
    """The paths whose values do not come from the source text, sorted."""
    specs = SPECS[route]
    text = normalise(source)
    found = []
    for path, kind in specs.items():
        value = value_at(reply, path)
        if value is None or kind == LABEL:
            continue
        if not _grounded(kind, value, text):
            found.append(path)
    return sorted(found)


def normalise(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"\s+", " ", folded).strip()


def _grounded(kind: str, value: Any, text: str) -> bool:
    if kind == SPAN:
        return isinstance(value, str) and _has_phrase(text, value)
    if kind == NUMBER:
        return _is_number(value) and any(math.isclose(value, n) for n in numbers_in(text))
    if kind == DURATION:
        return _is_number(value) and any(math.isclose(value, n) for n in durations_in(text))
    if kind == PHONE:
        # Copied as written also counts, so a malformed number reaches the format check.
        return isinstance(value, str) and (_has_phone(text, value) or _has_phrase(text, value))
    if kind == CURRENCY:
        if not isinstance(value, str):
            return False
        names = CURRENCY_NAMES.get(value.upper(), (value,))
        return any(_has_phrase(text, name) for name in names)
    if kind == LEAVE_TYPE:
        if value not in LEAVE_WORDS:
            return value == "other"  # a label: code escalates it whatever the text says
        return any(_has_phrase(text, word) for word in LEAVE_WORDS[value])
    raise ValueError(f"unknown grounding kind: {kind}")


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _has_phrase(text: str, value: str) -> bool:
    wanted = normalise(value).strip(EDGE_PUNCTUATION)
    if not wanted:
        return False
    return re.search(rf"(?<!\w){re.escape(wanted)}(?!\w)", text) is not None


def _has_phone(text: str, value: str) -> bool:
    wanted = normalise_mobile(value)
    return any(normalise_mobile(span) == wanted for span in PHONE_SPAN.findall(text))


def numbers_in(text: str) -> list[float]:
    """Every number the text states, in digits (with separators) or in words."""
    text = IDENTIFIER.sub(" ", text)
    found = [float(re.sub(r"[ ,]", "", m)) for m in DIGIT_NUMBER.findall(text)]
    return found + _word_numbers(TOKEN.findall(text.replace("-", " ")))


def _word_numbers(tokens: list[str]) -> list[float]:
    found: list[float] = []
    total = current = 0
    in_run = False
    for index, token in enumerate(tokens):
        nxt = tokens[index + 1] if index + 1 < len(tokens) else ""
        if token in UNITS:
            current += UNITS[token]
        elif token in TENS:
            current += TENS[token]
        elif token in ("a", "an") and nxt in ("hundred", "thousand") and not in_run:
            current = 1
        elif token == "hundred" and in_run:
            current = (current or 1) * 100
        elif token == "thousand" and in_run:
            total += (current or 1) * 1000
            current = 0
        elif token == "and" and in_run:
            continue
        else:
            if in_run:
                found.append(float(total + current))
            total = current = 0
            in_run = False
            continue
        in_run = True
    if in_run:
        found.append(float(total + current))
    return found


def durations_in(text: str) -> list[float]:
    """Every duration in minutes that the text states with a unit."""
    tokens = TOKEN.findall(text.replace("-", " "))
    found = []
    for index, token in enumerate(tokens):
        if token in HOUR_WORDS:
            scale = 60
        elif token in MINUTE_WORDS:
            scale = 1
        else:
            continue
        before = tokens[max(0, index - 3) : index]
        amount = _amount_before(before)
        if amount is not None:
            found.append(amount * scale)
    return found


def _amount_before(before: list[str]) -> float | None:
    if not before:
        return None
    last = before[-1]
    if re.fullmatch(r"\d+(?:\.\d+)?", last):
        return float(last)
    if last in ("a", "an"):
        return 0.5 if len(before) >= 2 and before[-2] == "half" else 1.0
    if last in UNITS or last in TENS:
        words = [last]
        if len(before) >= 2 and before[-2] in TENS and last in UNITS:
            words.insert(0, before[-2])
        values = _word_numbers(words)
        return values[0] if values else None
    return None
