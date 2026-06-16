"""Tool Router - executes tool calls with timeout and structured results."""

from __future__ import annotations

import asyncio
from typing import Any

from .registry import get_tool


async def execute_tool(tool_id: str, params: dict[str, Any]) -> dict[str, Any]:
    tool = get_tool(tool_id)
    if not tool:
        return {"tool": tool_id, "status": "error", "data": {"error": f"Unknown tool: {tool_id}"}}

    budget_ms = tool.get("call_budget_ms", 2000)
    try:
        result = await asyncio.wait_for(
            _run_tool(tool_id, params),
            timeout=budget_ms / 1000,
        )
        return {"tool": tool_id, "status": "success", "data": result}
    except asyncio.TimeoutError:
        return {"tool": tool_id, "status": "timeout", "data": {"error": f"Tool exceeded {budget_ms}ms budget"}}
    except Exception as e:
        return {"tool": tool_id, "status": "error", "data": {"error": str(e)}}


async def _run_tool(tool_id: str, params: dict[str, Any]) -> dict[str, Any]:
    if tool_id == "web_search":
        from aiohttp import ClientSession
        async with ClientSession() as session:
            async with session.get(
                "https://api.duckduckgo.com/",
                params={"q": params.get("query", ""), "format": "json"},
            ) as resp:
                return await resp.json()
    return {}
