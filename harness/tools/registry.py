"""Tool registration and dependency-free JSON-schema subset validation."""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ToolHandler = Callable[[Path, dict[str, Any]], Any]


class ToolRegistrationError(ValueError):
    pass


class ArgumentsInvalidError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ToolSpec:
    tool_id: str
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler
    timeout_s: float = 3.0
    output_limit_bytes: int = 200_000
    receipt_class: str = "transactional"
    side_effect_level: str = "none"
    confirmation_policy: str = "not_required"

    def public_schema(self) -> dict[str, object]:
        schema = copy.deepcopy(self.input_schema)
        for field in schema.get("properties", {}).values():
            field.pop("maxUtf8Bytes", None)
        return {
            "tool_id": self.tool_id,
            "description": self.description,
            "input_schema": schema,
            "side_effect_level": self.side_effect_level,
            "confirmation_policy": self.confirmation_policy,
        }


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.tool_id in self._tools:
            raise ToolRegistrationError(f"duplicate tool: {spec.tool_id}")
        if spec.receipt_class not in {"transactional", "verifiable", "fire_and_forget"}:
            raise ToolRegistrationError(f"invalid receipt class for {spec.tool_id}")
        if spec.timeout_s <= 0 or spec.output_limit_bytes <= 0:
            raise ToolRegistrationError(f"invalid limits for {spec.tool_id}")
        if spec.side_effect_level not in {"none", "local_reversible"}:
            raise ToolRegistrationError(f"invalid side-effect level for {spec.tool_id}")
        if spec.confirmation_policy not in {"not_required", "required_when_overwriting"}:
            raise ToolRegistrationError(f"invalid confirmation policy for {spec.tool_id}")
        self._tools[spec.tool_id] = spec

    def get(self, tool_id: str) -> ToolSpec | None:
        return self._tools.get(tool_id)

    def tool_ids(self) -> list[str]:
        return sorted(self._tools)

    def schemas(self, tool_ids: list[str]) -> list[dict[str, object]]:
        return [
            self._tools[tool_id].public_schema() for tool_id in tool_ids if tool_id in self._tools
        ]

    def validate(self, tool_id: str, arguments: object) -> dict[str, Any]:
        spec = self.get(tool_id)
        if spec is None:
            raise ArgumentsInvalidError("unknown_tool")
        if not isinstance(arguments, dict):
            raise ArgumentsInvalidError("arguments_not_object")
        schema = spec.input_schema
        required = schema.get("required", [])
        for name in required:
            if name not in arguments:
                raise ArgumentsInvalidError(f"missing_argument:{name}")
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            unknown = set(arguments) - set(properties)
            if unknown:
                raise ArgumentsInvalidError(f"unknown_argument:{sorted(unknown)[0]}")
        for name, value in arguments.items():
            field = properties.get(name)
            if field is None:
                continue
            expected = field.get("type")
            if expected == "string" and not isinstance(value, str):
                raise ArgumentsInvalidError(f"wrong_type:{name}")
            if expected == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
                raise ArgumentsInvalidError(f"wrong_type:{name}")
            if "maxLength" in field and isinstance(value, str) and len(value) > field["maxLength"]:
                raise ArgumentsInvalidError(f"too_long:{name}")
            if (
                "maxUtf8Bytes" in field
                and isinstance(value, str)
                and len(value.encode("utf-8")) > field["maxUtf8Bytes"]
            ):
                raise ArgumentsInvalidError(f"too_large:{name}")
            if "enum" in field and value not in field["enum"]:
                raise ArgumentsInvalidError(f"invalid_value:{name}")
        return dict(arguments)
