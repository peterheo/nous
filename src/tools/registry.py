"""Tool Registry - defines available tools and their schemas."""

from __future__ import annotations

from typing import Any


TOOL_REGISTRY: dict[str, dict[str, Any]] = {
    "web_search": {
        "tool_id": "web_search",
        "description": "Search the web for current information",
        "trigger_conditions": ["current events", "real-time data", "unknown entity lookup"],
        "input_schema": {"query": "string"},
        "output_schema": {"results": "array", "source_urls": "array"},
        "call_budget_ms": 2000,
        "fallback": "inform_user_no_realtime_data",
    },
}


def get_tool(tool_id: str) -> dict[str, Any] | None:
    return TOOL_REGISTRY.get(tool_id)
