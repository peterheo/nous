"""Shared dependency-free JSON-RPC stdio runtime for narrow MCP bridges."""

from __future__ import annotations

import json
import os
import sys
from typing import Any

PROTOCOL_VERSION = "2025-11-25"


def encoded(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _respond(request_id: Any, result: dict[str, Any]) -> None:
    sys.stdout.write(encoded({"jsonrpc": "2.0", "id": request_id, "result": result}) + "\n")
    sys.stdout.flush()


def _respond_error(request_id: Any, code: int, message: str) -> None:
    payload = {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
    sys.stdout.write(encoded(payload) + "\n")
    sys.stdout.flush()


def _tool_result(
    request_id: Any,
    *,
    text: str,
    is_error: bool,
    structured: dict[str, Any] | None = None,
) -> None:
    result: dict[str, Any] = {"content": [{"type": "text", "text": text}], "isError": is_error}
    if structured is not None:
        result["structuredContent"] = structured
    _respond(request_id, result)


def _call(config, tools, bridge_error, request_id: Any, params: object) -> None:
    if not isinstance(params, dict):
        _tool_result(request_id, text="invalid_call", is_error=True)
        return
    entry = tools.get(params.get("name"))
    if entry is None:
        _tool_result(request_id, text="unknown_tool", is_error=True)
        return
    arguments = params.get("arguments", {})
    if not isinstance(arguments, dict):
        _tool_result(request_id, text="invalid_arguments", is_error=True)
        return
    try:
        outcome = entry[2](config, arguments)
    except bridge_error as error:
        text = str(error)
        credential = os.environ.get("MCP_CREDENTIAL", "")
        if credential:
            text = text.replace(credential, "[REDACTED]")
        _tool_result(request_id, text=text, is_error=True)
    except Exception:
        _tool_result(request_id, text="bridge_internal_error", is_error=True)
    else:
        text, structured = outcome if isinstance(outcome, tuple) else (outcome, None)
        _tool_result(request_id, text=text, is_error=False, structured=structured)


def run_server(*, config, tools, server_name: str, server_version: str, bridge_error) -> None:
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(message, dict) or "id" not in message:
            continue
        request_id = message["id"]
        method = message.get("method")
        if method == "initialize":
            _respond(
                request_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": server_name, "version": server_version},
                },
            )
        elif method == "ping":
            _respond(request_id, {})
        elif method == "tools/list":
            _respond(
                request_id,
                {
                    "tools": [
                        {
                            "name": name,
                            "description": entry[0],
                            "inputSchema": entry[1],
                            "annotations": {
                                "readOnlyHint": True,
                                "destructiveHint": False,
                                "openWorldHint": True,
                            },
                        }
                        for name, entry in tools.items()
                    ]
                },
            )
        elif method == "tools/call":
            _call(config, tools, bridge_error, request_id, message.get("params"))
        else:
            _respond_error(request_id, -32601, f"method not found: {method}")
