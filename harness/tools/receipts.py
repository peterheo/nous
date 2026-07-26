"""Canonical durable tool-observation envelope."""

from __future__ import annotations

from typing import Any


def receipt_envelope(
    *,
    tool_id: str,
    ok: bool,
    output: Any = None,
    error: str | None = None,
    truncated: bool = False,
) -> dict[str, Any]:
    return {
        "error": error,
        "ok": ok,
        "output": output,
        "tool_id": tool_id,
        "truncated": truncated,
    }
