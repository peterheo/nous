"""Small fail-closed validator for the JSON Schema subset used by the harness."""

from __future__ import annotations

import json
import re
from typing import Any


class SchemaValidationError(ValueError):
    pass


def parse_structured_target(content: str) -> dict[str, Any]:
    try:
        value = json.loads(content)
    except json.JSONDecodeError as error:
        raise SchemaValidationError("assistant target is not JSON") from error
    if not isinstance(value, dict):
        raise SchemaValidationError("assistant target is not an object")
    return value


def validate_schema(value: object, schema: dict[str, Any], path: str = "$") -> None:
    """Validate the constructs present in the harness's real output schemas."""
    expected = schema.get("type")
    if expected == "object":
        if not isinstance(value, dict):
            raise SchemaValidationError(f"{path}: expected object")
        properties = schema.get("properties", {})
        for required in schema.get("required", []):
            if required not in value:
                raise SchemaValidationError(f"{path}: missing {required}")
        if schema.get("additionalProperties") is False:
            extra = set(value) - set(properties)
            if extra:
                raise SchemaValidationError(f"{path}: unexpected fields {sorted(extra)}")
        for key, item in value.items():
            child = properties.get(key)
            if child is not None:
                validate_schema(item, child, f"{path}.{key}")
    elif expected == "array":
        if not isinstance(value, list):
            raise SchemaValidationError(f"{path}: expected array")
        if len(value) < int(schema.get("minItems", 0)):
            raise SchemaValidationError(f"{path}: too few items")
        if "maxItems" in schema and len(value) > int(schema["maxItems"]):
            raise SchemaValidationError(f"{path}: too many items")
        if schema.get("uniqueItems"):
            encoded = [json.dumps(item, sort_keys=True, separators=(",", ":")) for item in value]
            if len(encoded) != len(set(encoded)):
                raise SchemaValidationError(f"{path}: duplicate items")
        child = schema.get("items", {})
        for index, item in enumerate(value):
            validate_schema(item, child, f"{path}[{index}]")
    elif expected == "string":
        if not isinstance(value, str):
            raise SchemaValidationError(f"{path}: expected string")
        if len(value) < int(schema.get("minLength", 0)):
            raise SchemaValidationError(f"{path}: string is too short")
        if "maxLength" in schema and len(value) > int(schema["maxLength"]):
            raise SchemaValidationError(f"{path}: string is too long")
        if "pattern" in schema and re.fullmatch(str(schema["pattern"]), value) is None:
            raise SchemaValidationError(f"{path}: pattern mismatch")
    elif expected == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise SchemaValidationError(f"{path}: expected integer")
    elif expected == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SchemaValidationError(f"{path}: expected number")
    elif expected == "boolean" and not isinstance(value, bool):
        raise SchemaValidationError(f"{path}: expected boolean")
    if "enum" in schema and value not in schema["enum"]:
        raise SchemaValidationError(f"{path}: value is outside enum")
