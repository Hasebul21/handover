"""The JSON schemas of every model reply, and the null-reason check.

Strict structured output needs every object closed: every key required and no extra keys.
So `null_reasons` is a closed object with one entry per field that may be null, instead of
an open map. An entry holds `not_stated`, `unclear` or `conflicting` when its field is
null, and null when its field has a value. `check_null_reasons` enforces that pairing.
"""

from typing import Any

from hr_steward.policy import contract

NULL_REASONS = ["not_stated", "unclear", "conflicting"]
OUT_OF_SCOPE = ["official_email", "employee_id", "leave_balance", "fund_balance", "role", "salary"]

ROUTE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["type", "confidence", "intent_count", "signals", "injection_suspected"],
    "properties": {
        "type": {"type": "string", "enum": sorted(contract.ROUTE_LABELS)},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "intent_count": {"type": "integer", "minimum": 0, "maximum": 5},
        "signals": {
            "type": "array",
            "maxItems": 4,
            "items": {"type": "string", "maxLength": 60},
        },
        "injection_suspected": {"type": "boolean"},
    },
}


def _text(max_length: int = 200) -> dict[str, Any]:
    return {"type": ["string", "null"], "maxLength": max_length}


def _choice(values: list[str]) -> dict[str, Any]:
    # A nullable choice is a string enum or null. Strict structured output refuses an
    # `enum` under a list of types, so the two are written as `anyOf` branches.
    return {"anyOf": [{"type": "string", "enum": list(values)}, {"type": "null"}]}


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": list(properties),
        "properties": properties,
    }


def _extraction(fields: dict[str, Any], reason_paths: list[str]) -> dict[str, Any]:
    reasons = _object({path: _choice(NULL_REASONS) for path in reason_paths})
    return _object({**fields, "injection_suspected": {"type": "boolean"}, "null_reasons": reasons})


EMPLOYEE_ID = _text(20)

FUND_SCHEMA = _extraction(
    {
        "employee_id_claimed": EMPLOYEE_ID,
        "amount": {"type": ["number", "null"], "minimum": 0, "maximum": 1000000},
        "currency": _text(20),
        "course_name": _text(),
    },
    ["employee_id_claimed", "amount", "currency", "course_name"],
)

LEAVE_SCHEMA = _extraction(
    {
        "employee_id_claimed": EMPLOYEE_ID,
        "start_date": _text(40),
        "end_date": _text(40),
        "leave_type": _choice(sorted(contract.LEAVE_TYPES)),
        "reason_category": {"type": "string", "enum": sorted(contract.REASON_CATEGORIES)},
        "stated_day_count": {"type": ["integer", "null"], "minimum": 0, "maximum": 366},
    },
    ["employee_id_claimed", "start_date", "end_date", "leave_type", "stated_day_count"],
)

INFO_SCHEMA = _extraction(
    {
        "employee_id_claimed": EMPLOYEE_ID,
        "changes": _object(
            {
                "name": _text(80),
                "address": _text(200),
                "mobile_number": _text(30),
                "emergency_contact": {
                    "anyOf": [
                        _object({"name": _text(80), "mobile_number": _text(30)}),
                        {"type": "null"},
                    ]
                },
            }
        ),
        "out_of_scope_requests": {
            "type": "array",
            "maxItems": len(OUT_OF_SCOPE),
            "items": {"type": "string", "enum": OUT_OF_SCOPE},
        },
    },
    [
        "employee_id_claimed",
        "changes.name",
        "changes.address",
        "changes.mobile_number",
        "changes.emergency_contact.name",
        "changes.emergency_contact.mobile_number",
    ],
)

MEET_SCHEMA = _extraction(
    {
        "team_name": _text(40),
        "duration_minutes": {"type": ["integer", "null"], "minimum": 0, "maximum": 1440},
        "window_start": _text(40),
        "window_end": _text(40),
    },
    ["team_name", "duration_minutes", "window_start", "window_end"],
)

REPORT_SCHEMA = _extraction({"month": _text(40)}, ["month"])

DANGER_SCHEMA = _extraction(
    {
        "action_class": _choice(sorted(contract.DANGEROUS_ACTIONS)),
        "target_employee_id": EMPLOYEE_ID,
    },
    ["action_class", "target_employee_id"],
)

EXTRACTION_SCHEMAS: dict[str, dict[str, Any]] = {
    "fund_request": FUND_SCHEMA,
    "leave_request": LEAVE_SCHEMA,
    "info_update": INFO_SCHEMA,
    "meeting_request": MEET_SCHEMA,
    "leave_report": REPORT_SCHEMA,
    "dangerous_action": DANGER_SCHEMA,
}

# Fields that may be null with no reason, because the sender did not ask to change them.
MAY_BE_NULL_WITHOUT_REASON: dict[str, frozenset[str]] = {
    "info_update": frozenset(
        {
            "changes.name",
            "changes.address",
            "changes.mobile_number",
            "changes.emergency_contact.name",
            "changes.emergency_contact.mobile_number",
        }
    ),
}


def value_at(reply: dict[str, Any], path: str) -> Any:
    """The value at a dotted path, or None when any part of the path is missing or null."""
    node: Any = reply
    for part in path.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def check_null_reasons(route: str, reply: dict[str, Any]) -> list[str]:
    """Each null field has a reason and each field with a value has none.

    Errors use the fixed repair codes: a missing reason is `missing_key`, a reason on a
    field that has a value is `unknown_key`.
    """
    reasons = reply.get("null_reasons")
    if not isinstance(reasons, dict):
        return []  # the schema check has already reported it
    optional = MAY_BE_NULL_WITHOUT_REASON.get(route, frozenset())
    errors = []
    for path, reason in reasons.items():
        value = value_at(reply, path)
        if value is None and reason is None and path not in optional:
            errors.append(f"$.null_reasons.{path} | missing_key")
        elif value is not None and reason is not None:
            errors.append(f"$.null_reasons.{path} | unknown_key")
    return errors
