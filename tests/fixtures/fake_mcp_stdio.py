"""Minimal line-framed MCP server used only by the offline stdio client test."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def respond(request_id, result):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": request_id, "result": result}) + "\n")
    sys.stdout.flush()


try:
    for line in sys.stdin:
        message = json.loads(line)
        method = message.get("method")
        if "id" not in message:
            continue
        if method == "initialize":
            respond(
                message["id"],
                {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "nous-test-stdio", "version": "1"},
                },
            )
        elif method == "tools/list":
            respond(
                message["id"],
                {
                    "tools": [
                        {
                            "name": "environment",
                            "description": "Return the fake process environment",
                            "inputSchema": {"type": "object", "additionalProperties": False},
                        }
                    ]
                },
            )
        elif method == "tools/call":
            respond(
                message["id"],
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {
                                    "home": os.environ.get("HOME"),
                                    "safe": os.environ.get("SAFE"),
                                    "cwd": str(Path.cwd()),
                                }
                            ),
                        }
                    ],
                    "isError": False,
                },
            )
finally:
    Path("stdio-stopped").write_text("stopped", encoding="utf-8")
