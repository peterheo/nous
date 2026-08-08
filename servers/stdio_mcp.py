"""Shared dependency-free JSON-RPC stdio runtime for narrow MCP bridges.

A bridge describes itself with a ``tools`` mapping of
``name -> (description, input_schema, handler)``, optionally with a fourth
element overriding the advertised annotations. The default describes the
read-only, open-world tool most bridges expose; a bridge with write tools MUST
override it per tool rather than letting a write advertise itself as a read.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

PROTOCOL_VERSION = "2025-11-25"

READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "openWorldHint": True,
}


def _annotations(entry: tuple) -> dict[str, Any]:
    return dict(entry[3]) if len(entry) > 3 else dict(READ_ONLY_ANNOTATIONS)


def _default_redact(text: str) -> str:
    """Keep the injected credential out of an error string."""
    credential = os.environ.get("MCP_CREDENTIAL", "")
    return text.replace(credential, "[REDACTED]") if credential else text


def encoded(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


# One writer at a time. Concurrent calls answer whenever they finish, and two
# half-written lines interleaved on stdout would corrupt the framing for every
# later message, not just the two that collided.
_WRITE = threading.Lock()


def _write(payload: dict[str, Any]) -> None:
    line = encoded(payload) + "\n"
    with _WRITE:
        sys.stdout.write(line)
        sys.stdout.flush()


def _respond(request_id: Any, result: dict[str, Any]) -> None:
    _write({"jsonrpc": "2.0", "id": request_id, "result": result})


def _respond_error(request_id: Any, code: int, message: str) -> None:
    _write({"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}})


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


def _call(config, tools, bridge_error, redact, request_id: Any, params: object) -> None:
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
        _tool_result(request_id, text=redact(str(error)), is_error=True)
    except Exception:
        _tool_result(request_id, text="bridge_internal_error", is_error=True)
    else:
        text, structured = outcome if isinstance(outcome, tuple) else (outcome, None)
        _tool_result(request_id, text=text, is_error=False, structured=structured)


def run_server(
    *,
    config,
    tools,
    server_name: str,
    server_version: str,
    bridge_error,
    redact=_default_redact,
    max_workers: int = 1,
) -> None:
    """Serve one bridge over stdio until stdin closes.

    ``redact`` scrubs a bridge error before it is written out. The default
    covers the single injected credential; a bridge holding several secret
    values (an OAuth client secret, a refresh token, a live access token)
    passes its own so that none of them can be echoed in an error.

    ``max_workers`` is how many ``tools/call`` requests this bridge may serve
    at once, and it defaults to one — the behavior every bridge had before
    2026-08-08 — because concurrency is only safe for a handler that shares no
    mutable state. `gmail_bridge` and `gcal_bridge` cache an OAuth access token
    in module globals and must stay at one; the read-only search and fetch
    bridges build every request from scratch and opt in. A host may admit a
    parallel batch, but the batch is only actually concurrent if the bridge
    serving it says so here.

    Only ``tools/call`` is dispatched. The handshake and ``tools/list`` are
    immediate and stay on the reader thread, so a bridge cannot answer
    ``initialize`` after the call that followed it.
    """
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        _serve(pool, sys.stdin, config, tools, server_name, server_version, bridge_error, redact)


def _serve(pool, stream, config, tools, server_name, server_version, bridge_error, redact) -> None:
    for line in stream:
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
                            "annotations": _annotations(entry),
                        }
                        for name, entry in tools.items()
                    ]
                },
            )
        elif method == "tools/call":
            pool.submit(
                _call, config, tools, bridge_error, redact, request_id, message.get("params")
            )
        else:
            _respond_error(request_id, -32601, f"method not found: {method}")
