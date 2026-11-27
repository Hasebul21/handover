"""Check a parsed model reply against its JSON schema, in code.

It covers the subset the prompt schemas use: `type` (one or a list), `enum`, `properties`,
`required`, `additionalProperties: false`, `items`, `maxItems`, `maxLength`, `minimum`,
`maximum` and `anyOf`. Each error is `PATH | CODE` with a code from the fixed list in the
repair prompt. No error repeats a value from the reply, so the list is safe to trace and
to send back to the model.
"""

from typing import Any

ERROR_CODES = (
    "not_json",
    "missing_key",
    "unknown_key",
    "expected_type",
    "not_in_enum",
    "out_of_range",
    "too_long",
)

_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


def check(reply: Any, schema: dict[str, Any]) -> list[str]:
    """The errors in the reply, or an empty list when it is valid."""
    if reply is None:
        return ["$ | not_json"]
    errors: list[str] = []
    _check(reply, schema, "$", errors)
    return errors


def _check(value: Any, schema: dict[str, Any], path: str, errors: list[str]) -> None:
    if "anyOf" in schema:
        if not any(_valid(value, branch) for branch in schema["anyOf"]):
            errors.append(f"{path} | expected_type")
        return
    wanted = schema.get("type")
    if wanted is not None:
        kinds = wanted if isinstance(wanted, list) else [wanted]
        if not any(_TYPES[k](value) for k in kinds):
            errors.append(f"{path} | expected_type")
            return
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path} | not_in_enum")
        return
    if isinstance(value, dict):
        _check_object(value, schema, path, errors)
    elif isinstance(value, list):
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path} | too_long")
        item_schema = schema.get("items")
        if item_schema is not None:
            for index, item in enumerate(value):
                _check(item, item_schema, f"{path}[{index}]", errors)
    elif isinstance(value, str):
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path} | too_long")
    elif _TYPES["number"](value):
        low, high = schema.get("minimum"), schema.get("maximum")
        if (low is not None and value < low) or (high is not None and value > high):
            errors.append(f"{path} | out_of_range")


def _check_object(
    value: dict[str, Any], schema: dict[str, Any], path: str, errors: list[str]
) -> None:
    properties = schema.get("properties", {})
    for key in schema.get("required", []):
        if key not in value:
            errors.append(f"{path}.{key} | missing_key")
    for key, item in value.items():
        if key not in properties:
            if schema.get("additionalProperties") is False:
                # The key is code-made text only when it is a plain identifier.
                shown = (
                    key if isinstance(key, str) and key.isidentifier() and len(key) <= 40 else "*"
                )
                errors.append(f"{path}.{shown} | unknown_key")
            continue
        _check(item, properties[key], f"{path}.{key}", errors)


def _valid(value: Any, schema: dict[str, Any]) -> bool:
    found: list[str] = []
    _check(value, schema, "$", found)
    return not found
