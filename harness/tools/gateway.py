"""Validated, audited execution boundary for local read-only tools."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.store import events
from harness.store.db import Database, transaction
from harness.tools.registry import ArgumentsInvalidError, ToolRegistry, ToolSpec


@dataclass(frozen=True, slots=True)
class ToolResult:
    ok: bool
    tool_id: str
    output: Any = None
    truncated: bool = False
    error: str | None = None

    def observation(self) -> str:
        return json.dumps(
            {
                "error": self.error,
                "ok": self.ok,
                "output": self.output,
                "tool_id": self.tool_id,
                "truncated": self.truncated,
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )


class PathDeniedError(ValueError):
    pass


def _contains_symlink(workspace: Path, relative: Path) -> bool:
    current = workspace
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            return True
    return False


def resolve_workspace_path(workspace: Path, value: str) -> str:
    candidate = Path(value)
    if (
        candidate.is_absolute()
        or ".." in candidate.parts
        or _contains_symlink(workspace, candidate)
    ):
        raise PathDeniedError
    resolved = (workspace / candidate).resolve()
    if not resolved.is_relative_to(workspace):
        raise PathDeniedError
    return resolved.relative_to(workspace).as_posix()


def _validate_paths(workspace: Path, spec: ToolSpec, arguments: dict[str, Any]) -> dict[str, Any]:
    checked = dict(arguments)
    properties = spec.input_schema.get("properties", {})
    for name, field in properties.items():
        if name not in checked:
            continue
        if field.get("format") == "workspace_path":
            checked[name] = resolve_workspace_path(workspace, checked[name])
        elif field.get("format") == "workspace_glob":
            glob = Path(checked[name])
            if glob.is_absolute() or ".." in glob.parts:
                raise PathDeniedError
    return checked


def _cap_output(output: Any, limit: int) -> tuple[Any, bool]:
    encoded = json.dumps(output, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) <= limit:
        return output, False
    # A normalized string envelope keeps arbitrary result shapes bounded and
    # leaves ample room for JSON escaping and gateway metadata.
    source = encoded.decode("utf-8", errors="ignore")
    target = max(0, limit - 128)
    low, high = 0, len(source)
    while low < high:
        middle = (low + high + 1) // 2
        candidate = {"preview": source[:middle]}
        size = len(json.dumps(candidate, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if size <= target:
            low = middle
        else:
            high = middle - 1
    return {"preview": source[:low]}, True


class ToolGateway:
    def __init__(self, database: Database, registry: ToolRegistry, workspace: str | Path) -> None:
        self.database = database
        self.registry = registry
        self.workspace = Path(workspace).expanduser().resolve()

    def prepare(
        self, tool_id: str, arguments: object, *, allowed_tools: set[str]
    ) -> tuple[ToolSpec, dict[str, Any]]:
        """Authorize and normalize arguments without executing the tool."""
        spec = self.registry.get(tool_id)
        if spec is None or tool_id not in allowed_tools:
            raise ArgumentsInvalidError("tool_not_allowed")
        validated = self.registry.validate(tool_id, arguments)
        try:
            return spec, _validate_paths(self.workspace, spec, validated)
        except PathDeniedError as error:
            raise ArgumentsInvalidError("path_denied") from error

    def _event(
        self,
        *,
        trace_id: str,
        session_id: str | None,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        with transaction(self.database) as connection:
            events.append(
                connection,
                trace_id=trace_id,
                session_id=session_id,
                event_type=event_type,
                payload=payload,
            )

    async def execute(
        self,
        tool_id: str,
        arguments: object,
        *,
        allowed_tools: set[str],
        trace_id: str,
        session_id: str | None,
    ) -> ToolResult:
        try:
            spec, validated = self.prepare(tool_id, arguments, allowed_tools=allowed_tools)
        except ArgumentsInvalidError as error:
            reason = str(error)
            if reason not in {"tool_not_allowed", "path_denied"}:
                reason = "invalid_arguments"
            return self._deny(tool_id, reason, trace_id, session_id)

        self._event(
            trace_id=trace_id,
            session_id=session_id,
            event_type="tool_started",
            payload={"tool_id": tool_id},
        )
        try:
            output = await asyncio.wait_for(
                asyncio.to_thread(spec.handler, self.workspace, validated), timeout=spec.timeout_s
            )
        except TimeoutError:
            self._event(
                trace_id=trace_id,
                session_id=session_id,
                event_type="tool_failed",
                payload={"reason": "timeout", "tool_id": tool_id},
            )
            return ToolResult(ok=False, tool_id=tool_id, error="timeout")
        except Exception:
            self._event(
                trace_id=trace_id,
                session_id=session_id,
                event_type="tool_failed",
                payload={"reason": "execution_error", "tool_id": tool_id},
            )
            return ToolResult(ok=False, tool_id=tool_id, error="execution_error")

        output, truncated = _cap_output(output, spec.output_limit_bytes)
        self._event(
            trace_id=trace_id,
            session_id=session_id,
            event_type="tool_completed",
            payload={"tool_id": tool_id, "truncated": truncated},
        )
        return ToolResult(ok=True, tool_id=tool_id, output=output, truncated=truncated)

    def _deny(self, tool_id: str, reason: str, trace_id: str, session_id: str | None) -> ToolResult:
        self._event(
            trace_id=trace_id,
            session_id=session_id,
            event_type="tool_denied",
            payload={"reason": reason, "tool_id": tool_id},
        )
        return ToolResult(ok=False, tool_id=tool_id, error=reason)
