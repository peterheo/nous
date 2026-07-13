"""Workspace-rooted, read-only builtin tool implementations."""

from __future__ import annotations

import fnmatch
from pathlib import Path
from typing import Any

from harness.tools.registry import ToolRegistry, ToolSpec


def read_file(workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    path = workspace / arguments["path"]
    content = path.read_text(encoding="utf-8", errors="replace")
    return {"path": arguments["path"], "content": content}


def search_files(workspace: Path, arguments: dict[str, Any]) -> dict[str, object]:
    pattern = arguments["pattern"]
    glob = arguments.get("glob", "*")
    matches: list[dict[str, object]] = []
    for path in sorted(workspace.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(workspace).as_posix()
        if not fnmatch.fnmatch(relative, glob) and not fnmatch.fnmatch(path.name, glob):
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line_number, line in enumerate(lines, 1):
            if pattern in line:
                matches.append({"path": relative, "line": line_number, "text": line})
    return {"matches": matches}


def build_registry(*, write_file_max_bytes: int | None = None) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            tool_id="read_file",
            description="Read a UTF-8 text file inside the configured workspace.",
            input_schema={
                "type": "object",
                "required": ["path"],
                "additionalProperties": False,
                "properties": {
                    "path": {"type": "string", "maxLength": 4096, "format": "workspace_path"}
                },
            },
            handler=read_file,
        )
    )
    registry.register(
        ToolSpec(
            tool_id="search_files",
            description="Search text files inside the configured workspace.",
            input_schema={
                "type": "object",
                "required": ["pattern"],
                "additionalProperties": False,
                "properties": {
                    "pattern": {"type": "string", "maxLength": 4096},
                    "glob": {"type": "string", "maxLength": 4096, "format": "workspace_glob"},
                },
            },
            handler=search_files,
        )
    )
    if write_file_max_bytes is not None:
        from harness.tools.write import register_write_file

        register_write_file(registry, max_bytes=write_file_max_bytes)
    return registry
