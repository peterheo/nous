"""nous-status: read-only stdio MCP server reporting host operational health.

Operator-built first-party server (DECISIONS.md 2026-07-18, first server
ratification). Audit guarantees, enforced by construction and pinned by
tests/contract/test_provider_bridges.py:

- stdlib only; no third-party imports, no `mcp` SDK
- no sockets, no subprocesses, no writes — filesystem stat/statvfs reads only
- speaks newline-delimited JSON-RPC 2.0 over stdio; nothing else

Configuration is argv-only (the harness spawns absolute-path argv with an
operator-controlled environment): repeatable `--disk label=path` mounts to
report, optional `--store-dir` for database-file status, optional
`--backup-dir` for backup freshness.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

PROTOCOL_VERSION = "2025-11-25"
SERVER_NAME = "nous-status"
SERVER_VERSION = "1.0.1"
STARTED_AT = time.time()


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog=SERVER_NAME, add_help=False)
    parser.add_argument("--disk", action="append", default=[], metavar="LABEL=PATH")
    parser.add_argument("--store-dir", default=None)
    parser.add_argument("--backup-dir", default=None)
    return parser.parse_args(argv)


def _disks(pairs: list[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for pair in pairs or ["root=/"]:
        label, _, path = pair.partition("=")
        if label and path:
            result[label] = path
    return result or {"root": "/"}


def tool_server_info(config: argparse.Namespace) -> dict[str, Any]:
    return {
        "name": SERVER_NAME,
        "version": SERVER_VERSION,
        "pid": os.getpid(),
        "uptime_s": round(time.time() - STARTED_AT, 1),
        "disks": _disks(config.disk),
        "store_dir": config.store_dir,
        "backup_dir": config.backup_dir,
        "guarantees": "read-only; no sockets; no subprocesses; stdlib only",
    }


def tool_disk_usage(config: argparse.Namespace) -> dict[str, Any]:
    report: dict[str, Any] = {}
    for label, path in _disks(config.disk).items():
        try:
            usage = os.statvfs(path)
        except OSError as error:
            report[label] = {"path": path, "unavailable": str(error)}
            continue
        total = usage.f_frsize * usage.f_blocks
        free = usage.f_frsize * usage.f_bavail
        report[label] = {
            "path": path,
            "total_bytes": total,
            "free_bytes": free,
            "used_percent": round(100.0 * (1 - free / total), 1) if total else None,
        }
    return report


def tool_data_store_status(config: argparse.Namespace) -> dict[str, Any]:
    if not config.store_dir:
        return {"configured": False, "note": "no --store-dir configured"}
    directory = Path(config.store_dir)
    if not directory.is_dir():
        return {"configured": True, "unavailable": f"not a directory: {directory}"}
    files = []
    for entry in sorted(directory.glob("*.db*")):
        stat = entry.stat()
        files.append(
            {
                "name": entry.name,
                "size_bytes": stat.st_size,
                "age_hours": round((time.time() - stat.st_mtime) / 3600, 2),
            }
        )
    return {"configured": True, "directory": str(directory), "files": files}


def tool_backup_status(config: argparse.Namespace) -> dict[str, Any]:
    if not config.backup_dir:
        return {
            "configured": False,
            "note": "no --backup-dir configured; see OPERATIONS_DURABILITY",
        }
    directory = Path(config.backup_dir)
    if not directory.is_dir():
        return {"configured": True, "unavailable": f"not a directory: {directory}"}
    newest: tuple[float, str] | None = None
    count = 0
    for entry in directory.iterdir():
        if not entry.is_file():
            continue
        count += 1
        mtime = entry.stat().st_mtime
        if newest is None or mtime > newest[0]:
            newest = (mtime, entry.name)
    if newest is None:
        return {"configured": True, "directory": str(directory), "count": 0, "note": "no backups"}
    return {
        "configured": True,
        "directory": str(directory),
        "count": count,
        "newest": newest[1],
        "newest_age_hours": round((time.time() - newest[0]) / 3600, 2),
    }


TOOLS: dict[str, tuple[str, Any]] = {
    "server_info": (
        "Report nous-status server identity, uptime in seconds, and configured probe paths.",
        tool_server_info,
    ),
    "disk_usage": (
        "Report total/free bytes and used percent for configured mounts.",
        tool_disk_usage,
    ),
    "data_store_status": (
        "Report size and age of database files in the configured store directory.",
        tool_data_store_status,
    ),
    "backup_status": (
        "Report backup count and newest-backup age for the configured backup directory.",
        tool_backup_status,
    ),
}

EMPTY_SCHEMA = {"type": "object", "additionalProperties": False}


def _respond(request_id: Any, result: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": request_id, "result": result}) + "\n")
    sys.stdout.flush()


def _respond_error(request_id: Any, code: int, message: str) -> None:
    payload = {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


def _call(config: argparse.Namespace, request_id: Any, params: dict[str, Any]) -> None:
    name = params.get("name")
    entry = TOOLS.get(name)
    if entry is None:
        _respond(
            request_id,
            {"content": [{"type": "text", "text": f"unknown tool: {name}"}], "isError": True},
        )
        return
    try:
        result = entry[1](config)
    except Exception as error:  # read-only probes may still hit OS errors
        _respond(
            request_id,
            {"content": [{"type": "text", "text": f"probe failed: {error}"}], "isError": True},
        )
        return
    _respond(
        request_id,
        {"content": [{"type": "text", "text": json.dumps(result)}], "isError": False},
    )


def main() -> None:
    config = _parse_args(sys.argv[1:])
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = message.get("method")
        if "id" not in message:
            continue  # notifications need no reply
        request_id = message["id"]
        if method == "initialize":
            _respond(
                request_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            )
        elif method == "ping":
            _respond(request_id, {})
        elif method == "tools/list":
            _respond(
                request_id,
                {
                    "tools": [
                        {"name": name, "description": entry[0], "inputSchema": EMPTY_SCHEMA}
                        for name, entry in TOOLS.items()
                    ]
                },
            )
        elif method == "tools/call":
            _call(config, request_id, message.get("params") or {})
        else:
            _respond_error(request_id, -32601, f"method not found: {method}")


if __name__ == "__main__":
    main()
