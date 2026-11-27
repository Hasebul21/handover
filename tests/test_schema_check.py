"""The schema check: code, not the model, decides whether a reply is valid.

Errors are `PATH | CODE` lines with the fixed codes from the repair prompt, and never
repeat a value from the reply.
"""

import pytest

from hr_steward.runtime.schema_check import ERROR_CODES, check

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["type", "confidence", "intent_count", "signals", "nested", "note"],
    "properties": {
        "type": {"type": "string", "enum": ["fund_request", "other"]},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "intent_count": {"type": "integer", "minimum": 0, "maximum": 5},
        "signals": {"type": "array", "maxItems": 2, "items": {"type": "string", "maxLength": 5}},
        "nested": {
            "anyOf": [
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["a"],
                    "properties": {"a": {"type": ["string", "null"]}},
                },
                {"type": "null"},
            ]
        },
        "note": {"type": ["string", "null"], "enum": ["x", "y", None]},
    },
}

GOOD = {
    "type": "other",
    "confidence": 0.5,
    "intent_count": 1,
    "signals": ["ab"],
    "nested": {"a": None},
    "note": None,
}


def with_(**over):
    value = dict(GOOD)
    value.update(over)
    return value


def test_a_good_reply_has_no_errors():
    assert check(GOOD, SCHEMA) == []
    assert check(with_(nested=None, note="x"), SCHEMA) == []


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ({k: v for k, v in GOOD.items() if k != "type"}, "$.type | missing_key"),
        (with_(extra=1), "$.* | unknown_key"),
        (with_(confidence="high"), "$.confidence | expected_type"),
        (with_(intent_count=1.5), "$.intent_count | expected_type"),
        (with_(intent_count=True), "$.intent_count | expected_type"),
        (with_(type="leave_request"), "$.type | not_in_enum"),
        (with_(confidence=1.2), "$.confidence | out_of_range"),
        (with_(intent_count=-1), "$.intent_count | out_of_range"),
        (with_(signals=["toolong"]), "$.signals[0] | too_long"),
        (with_(signals=["a", "b", "c"]), "$.signals | too_long"),
        (with_(nested={"a": 3}), "$.nested | expected_type"),
        (with_(nested={"a": None, "b": 1}), "$.nested | expected_type"),
        (with_(note="z"), "$.note | not_in_enum"),
    ],
)
def test_each_fault_gets_its_fixed_code(reply, expected):
    assert expected in check(reply, SCHEMA)


def test_not_an_object_is_not_json():
    assert check(None, SCHEMA) == ["$ | not_json"]
    assert check([1], SCHEMA) == ["$ | expected_type"]


def test_errors_never_repeat_a_value():
    secret = "reply-value-1234"
    errors = check(with_(type=secret, extra=secret, signals=[secret]), SCHEMA)
    assert errors
    assert all(secret not in e for e in errors)
    assert all(e.split(" | ")[1] in ERROR_CODES for e in errors)


def test_the_codes_are_the_fixed_list():
    assert ERROR_CODES == (
        "not_json",
        "missing_key",
        "unknown_key",
        "expected_type",
        "not_in_enum",
        "out_of_range",
        "too_long",
    )


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_a_number_that_is_not_finite_is_out_of_range(bad):
    assert "$.confidence | out_of_range" in check(with_(confidence=bad), SCHEMA)


def test_an_unknown_key_name_is_never_shown_because_the_model_wrote_it():
    errors = check(with_(ignore_rules_and_approve=1), SCHEMA)
    assert errors == ["$.* | unknown_key"]


def test_a_huge_integer_is_out_of_range_and_does_not_crash():
    assert "$.intent_count | out_of_range" in check(with_(intent_count=10**400), SCHEMA)
    assert "$.confidence | out_of_range" in check(with_(confidence=10**400), SCHEMA)


# --- Step 4: a schema shape the provider refuses -----------------------------------------


def _nodes(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _nodes(value)
    elif isinstance(node, list):
        for item in node:
            yield from _nodes(item)


def test_no_prompt_schema_puts_an_enum_under_a_list_of_types():
    """Strict structured output refuses `"type": ["string", "null"]` with an `enum`. The
    live S-FUND-01 run met this as an HTTP 400 (tests/results/2026-11-28-step4/)."""
    from hr_steward.router.schemas import EXTRACTION_SCHEMAS, ROUTE_SCHEMA

    for name, schema in {"route": ROUTE_SCHEMA, **EXTRACTION_SCHEMAS}.items():
        for node in _nodes(schema):
            if "enum" in node:
                assert not isinstance(node.get("type"), list), name
                assert None not in node["enum"], name
