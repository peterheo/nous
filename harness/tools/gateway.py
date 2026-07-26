"""Validated, audited execution boundary for local read-only tools."""

from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.config import CredentialSettings, EgressSettings
from harness.mcp.client import MCPProtocolError, McpRequest
from harness.memory import secrets
from harness.store import events, tasks
from harness.store import mcp as mcp_store
from harness.store.db import Database, transaction
from harness.tools.credentials import (
    CredentialUnavailable,
    FileCredentials,
    KeychainCredentials,
    build_credentials,
)
from harness.tools.egress import EgressDenied, EgressExecutor
from harness.tools.external import ExternalRequest
from harness.tools.receipts import receipt_envelope
from harness.tools.registry import (
    ArgumentsInvalidError,
    ToolRegistry,
    ToolSpec,
    reset_cancellation_event,
    set_cancellation_event,
)


@dataclass(frozen=True, slots=True)
class ToolResult:
    ok: bool
    tool_id: str
    output: Any = None
    truncated: bool = False
    error: str | None = None

    def receipt(self) -> dict[str, Any]:
        return receipt_envelope(
            tool_id=self.tool_id,
            ok=self.ok,
            output=self.output,
            error=self.error,
            truncated=self.truncated,
        )

    def observation(self) -> str:
        return json.dumps(
            self.receipt(),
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


def _drop_redacted_results(output: Any) -> tuple[Any, int, list[str]]:
    """Split detector hits out of a results[] body: (filtered output, dropped, patterns)."""
    if not isinstance(output, dict):
        return output, 0, []
    body = output.get("body")
    container = "body"
    if not isinstance(body, dict) or not isinstance(body.get("results"), list):
        body = output.get("mcp_result")
        container = "mcp_result"
    if isinstance(body, list):
        results = body
        direct_list = True
    elif isinstance(body, dict) and isinstance(body.get("results"), list):
        results = body["results"]
        direct_list = False
    else:
        return output, 0, []
    kept: list[Any] = []
    patterns: list[str] = []
    for item in results:
        match = secrets.check(json.dumps(item, ensure_ascii=False, default=str))
        if match is None:
            kept.append(item)
        else:
            patterns.append(match.pattern)
    if not patterns:
        return output, 0, []
    if direct_list:
        filtered = {**output, container: kept, "redacted_results": len(patterns)}
    else:
        filtered = {
            **output,
            container: {**body, "results": kept, "redacted_results": len(patterns)},
        }
    return filtered, len(patterns), patterns


def _redact_observation(value: Any) -> tuple[Any, int, list[str]]:
    if isinstance(value, str):
        result = secrets.redact(value)
        return result.value, result.count, list(result.patterns)
    if isinstance(value, list):
        output: list[Any] = []
        count = 0
        patterns: list[str] = []
        for item in value:
            clean, item_count, item_patterns = _redact_observation(item)
            output.append(clean)
            count += item_count
            patterns.extend(item_patterns)
        return output, count, patterns
    if isinstance(value, dict):
        output: dict[Any, Any] = {}
        count = 0
        patterns: list[str] = []
        for key, item in value.items():
            clean_key, key_count, key_patterns = _redact_observation(key)
            clean_item, item_count, item_patterns = _redact_observation(item)
            output[clean_key] = clean_item
            count += key_count + item_count
            patterns.extend(key_patterns)
            patterns.extend(item_patterns)
        return output, count, patterns
    return value, 0, []


def _json_string_spans(value: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start: int | None = None
    escaped = False
    for index, character in enumerate(value):
        if start is None:
            if character == '"':
                start = index + 1
            continue
        if escaped:
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == '"':
            spans.append((start, index))
            start = None
    return spans


def _redact_serialized_strings(value: str) -> tuple[str, int, list[str]]:
    redacted = value
    count = 0
    patterns: list[str] = []
    for start, end in reversed(_json_string_spans(value)):
        result = secrets.redact(value[start:end])
        if result.count:
            redacted = f"{redacted[:start]}{result.value}{redacted[end:]}"
            count += result.count
            patterns.extend(result.patterns)
    return redacted, count, patterns


def _serialized_secret(value: str) -> secrets.SecretMatch | None:
    for start, end in _json_string_spans(value):
        if match := secrets.check(value[start:end]):
            return match
    return None


class ToolGateway:
    def __init__(
        self,
        database: Database,
        registry: ToolRegistry,
        workspace: str | Path,
        *,
        egress: EgressExecutor | None = None,
        credentials: KeychainCredentials | FileCredentials | None = None,
        egress_settings: EgressSettings | None = None,
        credential_settings: CredentialSettings | None = None,
        mcp_manager: Any = None,
        max_observation_redactions: int = 10,
    ) -> None:
        self.database = database
        self.registry = registry
        self.workspace = Path(workspace).expanduser().resolve()
        self.egress = egress or (
            EgressExecutor(
                database,
                egress_settings,
                dynamic_host_provider=lambda: mcp_store.enabled_http_hosts(database),
            )
            if egress_settings is not None
            else None
        )
        self.credentials = credentials or (
            build_credentials(database, credential_settings)
            if credential_settings is not None
            else None
        )
        self.mcp_manager = mcp_manager
        self.max_observation_redactions = max_observation_redactions

    def prepare(
        self,
        tool_id: str,
        arguments: object,
        *,
        allowed_tools: set[str],
        allow_generated: bool = False,
    ) -> tuple[ToolSpec, dict[str, Any]]:
        """Authorize and normalize arguments without executing the tool."""
        spec = self.registry.get(tool_id)
        if spec is None or tool_id not in allowed_tools:
            raise ArgumentsInvalidError("tool_not_allowed")
        validated = self.registry.validate(tool_id, arguments, allow_generated=allow_generated)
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
        action_id: str | None = None,
        task_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> ToolResult:
        try:
            spec, validated = self.prepare(
                tool_id,
                arguments,
                allowed_tools=allowed_tools,
                allow_generated=True,
            )
        except ArgumentsInvalidError as error:
            reason = str(error)
            if reason not in {"tool_not_allowed", "path_denied"}:
                reason = "invalid_arguments"
            return self._deny(tool_id, reason, trace_id, session_id)

        if spec.mcp_server_id is not None:
            current = self.registry.get(tool_id)
            server = mcp_store.get_server(self.database, spec.mcp_server_id)
            if current is not spec or server is None or not server.enabled:
                return self._deny(tool_id, "mcp_server_removed", trace_id, session_id)

        if spec.side_effect_level == "external":
            try:
                if action_id is None:
                    raise ValueError
                action = tasks.get_action(self.database, action_id)
                disclosure = tasks.get_external_call(self.database, action_id)
                if (
                    disclosure is None
                    or action.tool_id != tool_id
                    or action.task_id != task_id
                    or action.idempotency_key != idempotency_key
                    or action.arguments_hash != tasks.arguments_hash(validated)
                    or action.status != "pending"
                    or (
                        spec.confirmation_policy == "always"
                        and (not action.requires_confirmation or action.confirmed_at is None)
                    )
                ):
                    raise ValueError
            except (ValueError, tasks.ActionNotFound):
                return self._deny(
                    tool_id,
                    "external_action_not_authorized",
                    trace_id,
                    session_id,
                )

        self._event(
            trace_id=trace_id,
            session_id=session_id,
            event_type="tool_started",
            payload={"tool_id": tool_id},
        )
        try:
            if spec.side_effect_level == "external":
                if spec.receipt_class == "fire_and_forget":
                    if action_id is None:
                        raise ValueError("fire_and_forget requires a durable action")
                    if not tasks.record_send_attempt(self.database, action_id, trace_id=trace_id):
                        raise ValueError("send attempt is already ambiguous")
                output = await asyncio.wait_for(
                    self._execute_external(
                        spec,
                        validated,
                        trace_id=trace_id,
                        session_id=session_id,
                        task_id=task_id,
                        idempotency_key=idempotency_key,
                    ),
                    timeout=spec.timeout_s,
                )
            else:
                cancellation = threading.Event()
                token = set_cancellation_event(cancellation)
                try:
                    output = await asyncio.wait_for(
                        asyncio.to_thread(spec.handler, self.workspace, validated),
                        timeout=spec.timeout_s,
                    )
                finally:
                    # Cancelling an asyncio.to_thread await does not stop its
                    # worker thread. Bounded builtins poll this signal and stop
                    # promptly after the gateway deadline.
                    cancellation.set()
                    reset_cancellation_event(token)
        except TimeoutError:
            self._event(
                trace_id=trace_id,
                session_id=session_id,
                event_type="tool_failed",
                payload={"reason": "timeout", "tool_id": tool_id},
            )
            return ToolResult(ok=False, tool_id=tool_id, error="timeout")
        except (EgressDenied, CredentialUnavailable) as error:
            reason = str(error)
            self._event(
                trace_id=trace_id,
                session_id=session_id,
                event_type="tool_failed",
                payload={"reason": reason, "tool_id": tool_id},
            )
            return ToolResult(ok=False, tool_id=tool_id, error=reason)
        except MCPProtocolError as error:
            if "unsupported_server_request" in str(error):
                reason = "mcp_unsupported_server_request"
            elif "mcp_server_removed" in str(error):
                reason = "mcp_server_removed"
            else:
                reason = "mcp_error"
            self._event(
                trace_id=trace_id,
                session_id=session_id,
                event_type="tool_failed",
                payload={"reason": reason, "tool_id": tool_id},
            )
            if reason == "mcp_unsupported_server_request":
                self._event(
                    trace_id=trace_id,
                    session_id=session_id,
                    event_type="mcp_unsupported_server_request",
                    payload={"tool_id": tool_id},
                )
            return ToolResult(ok=False, tool_id=tool_id, error=reason)
        except Exception:
            self._event(
                trace_id=trace_id,
                session_id=session_id,
                event_type="tool_failed",
                payload={"reason": "execution_error", "tool_id": tool_id},
            )
            return ToolResult(ok=False, tool_id=tool_id, error="execution_error")

        mcp_tool_failed = isinstance(output, dict) and output.pop("_mcp_tool_error", False) is True
        provider_failed = (
            spec.side_effect_level == "external"
            and isinstance(output, dict)
            and isinstance(output.get("status_code"), int)
            and output["status_code"] >= 300
        )
        secret_failed = isinstance(output, dict) and output.get("redacted") is True
        if not secret_failed:
            redacted_output, redaction_count, redaction_patterns = _redact_observation(output)
            serialized = json.dumps(redacted_output, ensure_ascii=False, default=str)
            serialized, serialized_count, serialized_patterns = _redact_serialized_strings(
                serialized
            )
            serialized_invalid = False
            if serialized_count:
                redaction_count += serialized_count
                redaction_patterns.extend(serialized_patterns)
                try:
                    redacted_output = json.loads(serialized)
                except json.JSONDecodeError:
                    serialized_invalid = True
                else:
                    serialized = json.dumps(redacted_output, ensure_ascii=False, default=str)
            remaining = (
                secrets.SecretMatch(redaction_patterns[0])
                if serialized_invalid
                else _serialized_secret(serialized)
            )
            if redaction_count:
                self._event(
                    trace_id=trace_id,
                    session_id=session_id,
                    event_type="tool_tokens_redacted",
                    payload={
                        "tool_id": tool_id,
                        "count": redaction_count,
                        "patterns": sorted(set(redaction_patterns)),
                    },
                )
            if redaction_count > self.max_observation_redactions or remaining is not None:
                pattern = (
                    remaining.pattern
                    if remaining is not None
                    else redaction_patterns[0]
                    if redaction_patterns
                    else "unknown"
                )
                output = {"redacted": True, "secret_pattern": pattern}
                if isinstance(redacted_output, dict) and isinstance(
                    redacted_output.get("status_code"), int
                ):
                    output["status_code"] = redacted_output["status_code"]
                secret_failed = True
            else:
                output = redacted_output
        output, truncated = _cap_output(output, spec.output_limit_bytes)
        failure_reason = (
            "mcp_tool_error"
            if mcp_tool_failed
            else "provider_http_error"
            if provider_failed
            else "secret_detected"
            if secret_failed
            else None
        )
        self._event(
            trace_id=trace_id,
            session_id=session_id,
            event_type="tool_failed" if failure_reason else "tool_completed",
            payload=(
                {"reason": failure_reason, "tool_id": tool_id}
                if failure_reason
                else {"tool_id": tool_id, "truncated": truncated}
            ),
        )
        return ToolResult(
            ok=failure_reason is None,
            tool_id=tool_id,
            output=output,
            truncated=truncated,
            error=failure_reason,
        )

    async def _execute_external(
        self,
        spec: ToolSpec,
        validated: dict[str, Any],
        *,
        trace_id: str,
        session_id: str | None,
        task_id: str | None,
        idempotency_key: str | None,
        verify: bool = False,
    ) -> Any:
        arguments = dict(validated)
        arguments["_idempotency_key"] = idempotency_key or ""
        handler = spec.verify if verify else spec.handler
        if handler is None:
            raise ValueError("verify handler is not registered")
        request = await asyncio.to_thread(handler, self.workspace, arguments)
        if isinstance(request, McpRequest):
            if self.mcp_manager is None or spec.mcp_server_id is None:
                raise MCPProtocolError("mcp_server_removed")
            server = mcp_store.get_server(self.database, spec.mcp_server_id)
            current = self.registry.get(spec.tool_id)
            if server is None or not server.enabled or current is not spec:
                raise MCPProtocolError("mcp_server_removed")
            credential: str | None = None
            if spec.credential_required:
                if self.credentials is None:
                    raise CredentialUnavailable("credential gateway unavailable")
                credential = self.credentials.fetch(
                    spec.credential_id or spec.tool_id,
                    trace_id=trace_id,
                    session_id=session_id,
                    task_id=task_id,
                )
            result = await self.mcp_manager.call_tool(
                request.server,
                request.tool,
                request.arguments,
                credential=credential,
            )
            output: Any = (
                result.structured_content
                if result.structured_content is not None
                else result.content
            )
            envelope = {
                "mcp_result": output,
                "omitted_content": result.omitted_content,
                "_mcp_tool_error": result.is_error,
            }
            if credential:
                serialized = json.dumps(envelope, ensure_ascii=False, default=str).replace(
                    credential, "[REDACTED]"
                )
                envelope = json.loads(serialized)
            filtered, dropped, patterns = _drop_redacted_results(envelope)
            if dropped:
                self._event(
                    trace_id=trace_id,
                    session_id=session_id,
                    event_type="tool_result_redacted",
                    payload={
                        "tool_id": spec.tool_id,
                        "dropped": dropped,
                        "patterns": sorted(set(patterns)),
                    },
                )
                remaining = filtered.get("mcp_result")
                if remaining == [] or (
                    isinstance(remaining, dict) and remaining.get("results") == []
                ):
                    return {
                        "redacted": True,
                        "secret_pattern": patterns[0],
                        "_mcp_tool_error": result.is_error,
                    }
                envelope = filtered
            return envelope
        if not isinstance(request, ExternalRequest):
            raise TypeError("external handler must return ExternalRequest or McpRequest")
        if self.egress is None:
            raise EgressDenied("external_gateway_unconfigured")
        headers = dict(request.headers or {})
        credential: str | None = None
        self.egress.authorize(
            request.url,
            declared_hosts=spec.hosts,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
        )
        if spec.credential_required:
            if self.credentials is None:
                raise CredentialUnavailable("credential gateway unavailable")
            credential = self.credentials.fetch(
                spec.tool_id,
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
            )
            headers["Authorization"] = f"Bearer {credential}"
        response = await self.egress.request(
            request.method,
            request.url,
            declared_hosts=spec.hosts,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
            timeout_s=spec.timeout_s,
            headers=headers,
            json=request.json_body,
            params=request.params,
        )
        try:
            body: Any = response.json()
        except ValueError:
            body = response.text
        output: Any = {"status_code": response.status_code, "body": body}
        serialized = json.dumps(output, ensure_ascii=False, default=str)
        if credential:
            serialized = serialized.replace(credential, "[REDACTED]")
            output = json.loads(serialized)
        # A detector hit inside one results[] item costs that item, not the
        # tool: the dirty item is dropped before the envelope scan so clean
        # siblings stay usable evidence. Nothing redacted is ever returned.
        filtered, dropped, patterns = _drop_redacted_results(output)
        if dropped:
            if not filtered["body"]["results"]:
                return {
                    "redacted": True,
                    "secret_pattern": patterns[0],
                    "status_code": response.status_code,
                }
            output = filtered
            serialized = json.dumps(output, ensure_ascii=False, default=str)
            self._event(
                trace_id=trace_id,
                session_id=session_id,
                event_type="tool_result_redacted",
                payload={
                    "tool_id": spec.tool_id,
                    "dropped": dropped,
                    "patterns": sorted(set(patterns)),
                },
            )
        return output

    async def verify_action(
        self,
        action: Any,
        *,
        trace_id: str,
        session_id: str | None,
    ) -> dict[str, Any]:
        spec = self.registry.get(action.tool_id)
        if spec is None or spec.receipt_class != "verifiable" or spec.verify is None:
            raise ValueError("action is not externally verifiable")
        disclosure = tasks.get_external_call(self.database, action.action_id)
        if disclosure is None or disclosure.tool_id != action.tool_id:
            raise ValueError("external action has no durable disclosure")
        if spec.confirmation_policy == "always" and (
            not action.requires_confirmation or action.confirmed_at is None
        ):
            raise ValueError("external action is not confirmed")
        self._event(
            trace_id=trace_id,
            session_id=session_id,
            event_type="reconciliation_started",
            payload={"action_id": action.action_id, "tool_id": action.tool_id},
        )
        output = await self._execute_external(
            spec,
            action.arguments,
            trace_id=trace_id,
            session_id=session_id,
            task_id=action.task_id,
            idempotency_key=action.idempotency_key,
            verify=True,
        )
        body = output.get("body") if isinstance(output, dict) else None
        is_mcp = isinstance(output, dict) and "mcp_result" in output
        if is_mcp:
            body = output["mcp_result"]
        if is_mcp and output.get("_mcp_tool_error") is True:
            status = "not_found"
        elif is_mcp:
            # MCP success is the protocol-level evidence that a lookup tool
            # observed its target. Structured lookup tools may additionally
            # report pending/missing through an explicit status field; plain
            # text success (the common bridge shape) is still completed.
            status = str(body.get("status", "completed")) if isinstance(body, dict) else "completed"
        elif isinstance(body, dict):
            status = str(
                body.get(
                    "status", "completed" if output.get("status_code", 500) < 300 else "not_found"
                )
            )
        else:
            status = "completed" if output.get("status_code", 500) < 300 else "not_found"
        verdict = (
            "pending"
            if status in {"pending", "processing"}
            else (
                "did_not_happen"
                if status in {"not_found", "missing"} or output.get("status_code") == 404
                else "completed"
            )
        )
        self._event(
            trace_id=trace_id,
            session_id=session_id,
            event_type="reconciliation_resolved",
            payload={"action_id": action.action_id, "tool_id": action.tool_id, "verdict": verdict},
        )
        return {"verdict": verdict, "evidence": output}

    def _deny(self, tool_id: str, reason: str, trace_id: str, session_id: str | None) -> ToolResult:
        self._event(
            trace_id=trace_id,
            session_id=session_id,
            event_type="tool_denied",
            payload={"reason": reason, "tool_id": tool_id},
        )
        return ToolResult(ok=False, tool_id=tool_id, error=reason)
