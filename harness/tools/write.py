"""Reversible workspace-local write tool."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from harness.tools.registry import ToolRegistry, ToolSpec


def write_file(
    workspace: Path, arguments: dict[str, Any], *, max_bytes: int | None = None
) -> dict[str, object]:
    relative = arguments["path"]
    content = arguments["content"]
    encoded = content.encode("utf-8")
    if max_bytes is not None and len(encoded) > max_bytes:
        raise ValueError("content_too_large")
    path = workspace / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return {
        "path": relative,
        "bytes": len(encoded),
        "sha256": hashlib.sha256(encoded).hexdigest(),
    }


def register_write_file(registry: ToolRegistry, *, max_bytes: int) -> None:
    # maxLength is a cheap character pre-filter; the agent dispatcher enforces
    # the normative UTF-8 byte cap before durable dispatch.
    def capped_write(workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
        return write_file(workspace, arguments, max_bytes=max_bytes)

    registry.register(
        ToolSpec(
            tool_id="write_file",
            description="Create or overwrite a UTF-8 file inside the configured workspace.",
            input_schema={
                "type": "object",
                "required": ["path", "content"],
                "additionalProperties": False,
                "properties": {
                    "path": {"type": "string", "maxLength": 4096, "format": "workspace_path"},
                    "content": {
                        "type": "string",
                        "maxLength": max_bytes,
                        "maxUtf8Bytes": max_bytes,
                    },
                },
            },
            handler=capped_write,
            timeout_s=5.0,
            output_limit_bytes=200_000,
            receipt_class="transactional",
            side_effect_level="local_reversible",
            confirmation_policy="required_when_overwriting",
        )
    )
