"""Validated, audited execution boundary for local read-only tools."""

from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.config import CredentialSettings, EgressSettings, GrantsSettings
from harness.mcp.client import MCPProtocolError, McpRequest
from harness.store import code_projects, events, tasks
from harness.store import grants as grant_store
from harness.store import mcp as mcp_store
from harness.store.db import Database, transaction
from harness.tools import observation
from harness.tools.credentials import (
    CredentialUnavailable,
    FileCredentials,
    KeychainCredentials,
    build_credentials,
)
from harness.tools.egress import EgressDenied, EgressExecutor
from harness.tools.external import ExternalRequest
from harness.tools.observation import ResultsFilter, drop_redacted_results
from harness.tools.paths import (
    PathDeniedError,
    PathPolicy,
    PathProtectedError,
    ProjectDisabledError,
    validate_paths,
)
from harness.tools.receipts import receipt_envelope
from harness.tools.redaction import redact_gmail_listing_fields, results_are_empty
from harness.tools.registry import (
    TOOL_INPUT_REASONS,
    ArgumentsInvalidError,
    ToolInputError,
    ToolRegistry,
    ToolSpec,
    reset_cancellation_event,
    reset_protected_paths,
    set_cancellation_event,
    set_protected_paths,
)


@dataclass(frozen=True, slots=True)
class ToolResult:
    ok: bool
    tool_id: str
    output: Any = None
    truncated: bool = False
    error: str | None = None

    def receipt(self, *, reconciliation: Any = None) -> dict[str, Any]:
        return receipt_envelope(
            tool_id=self.tool_id,
            ok=self.ok,
            output=self.output,
            error=self.error,
            truncated=self.truncated,
            reconciliation=reconciliation,
        )

    def observation(self) -> str:
        return json.dumps(
            self.receipt(),
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )


_GMAIL_LISTING_TOOL_ID = "mcp.gmail.list_messages"


class _AdmissionDeniedError(Exception):
    """Admission refused a call; ``reason`` is the audited denial reason.

    ``detail`` carries the one operator-set value a denial may name — the
    protected glob that matched. It is never free text and never model input,
    so it can reach the audit without widening the closed reason vocabulary.
    """

    def __init__(self, reason: str, *, detail: str | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def _failure_reason(error: Exception) -> str:
    """Map an execution failure to its audited reason.

    The order is the original except-chain order and must stay that way: a
    provider error that is also a protocol error is reported as the narrower
    one it was raised as.
    """
    if isinstance(error, TimeoutError):
        return "timeout"
    if isinstance(error, EgressDenied | CredentialUnavailable):
        return str(error)
    if isinstance(error, MCPProtocolError):
        text = str(error)
        if "unsupported_server_request" in text:
            return "mcp_unsupported_server_request"
        if "mcp_server_removed" in text:
            return "mcp_server_removed"
        return "mcp_error"
    # Last, and only for the closed vocabulary: a reason outside it falls
    # through to the opaque name rather than carrying the exception's text into
    # a model-visible receipt.
    if isinstance(error, ToolInputError) and error.reason in TOOL_INPUT_REASONS:
        return f"invalid_input:{error.reason}"
    return "execution_error"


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
        grants_settings: GrantsSettings | None = None,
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
        # Phase 9 §6.4: one standing path per gateway, or none at all. With
        # `[grants].enabled = false` this is `None` and every dispatch takes
        # the Phase 6 path byte for byte — there is no second code path to
        # keep correct, only an absent hook.
        self.standing_grant = (
            grant_store.standing_path(global_cap=grants_settings.global_daily_standing_cap)
            if grants_settings is not None and grants_settings.enabled
            else None
        )

    def path_policy(self, task_id: str | None) -> PathPolicy:
        """Where this call's paths resolve, and what is unwritable inside.

        Chosen once per call from durable state the model never writes: a task
        carries an operator-set `project_id` or it does not. A task with no
        project — every task that predates Phase 13 — gets `[workspace].root`
        and an empty protected set, which is byte-for-byte the prior behavior.

        A task whose project was *disabled* mid-flight is a third case and
        raises (§6.7). Folding it into the first would silently relocate the
        task's writes from the tree it planned against into the workspace,
        which is a worse outcome than the denial the operator asked for by
        disabling the project.
        """
        if code_projects.is_bound_to_disabled_project(self.database, task_id):
            raise ProjectDisabledError
        project = code_projects.enabled_for_task(self.database, task_id)
        if project is None:
            return PathPolicy(root=self.workspace, protected=())
        return PathPolicy(root=project.root, protected=project.protected_globs)

    def prepare(
        self,
        tool_id: str,
        arguments: object,
        *,
        allowed_tools: set[str],
        allow_generated: bool = False,
        task_id: str | None = None,
        policy: PathPolicy | None = None,
    ) -> tuple[ToolSpec, dict[str, Any]]:
        """Authorize and normalize arguments without executing the tool."""
        spec = self.registry.get(tool_id)
        if spec is None or tool_id not in allowed_tools:
            raise ArgumentsInvalidError("tool_not_allowed")
        validated = self.registry.validate(tool_id, arguments, allow_generated=allow_generated)
        # Resolved by the caller when there is one, so validation and execution
        # cannot disagree about which root this call is confined to.
        policy = policy if policy is not None else self.path_policy(task_id)
        try:
            return spec, validate_paths(policy.root, spec, validated, protected=policy.protected)
        except PathProtectedError as error:
            denial = ArgumentsInvalidError("path_protected")
            denial.glob = error.glob
            raise denial from error
        except PathDeniedError as error:
            raise ArgumentsInvalidError("path_denied") from error

    def _event(
        self,
        *,
        trace_id: str,
        session_id: str | None,
        event_type: str,
        payload: dict[str, Any],
        task_id: str | None = None,
    ) -> None:
        with transaction(self.database) as connection:
            events.append(
                connection,
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                event_type=event_type,
                payload=payload,
            )

    def _admit(
        self,
        tool_id: str,
        arguments: object,
        *,
        allowed_tools: set[str],
        action_id: str | None,
        task_id: str | None,
        idempotency_key: str | None,
        policy: PathPolicy | None = None,
    ) -> tuple[ToolSpec, dict[str, Any]]:
        """Decide whether this call may run at all, in the original gate order.

        Raises :class:`_AdmissionDeniedError` with the reason to audit. Every gate is
        fail-closed: nothing here may return a spec it has not fully cleared.
        """
        try:
            spec, validated = self.prepare(
                tool_id,
                arguments,
                allowed_tools=allowed_tools,
                allow_generated=True,
                task_id=task_id,
                policy=policy,
            )
        except ArgumentsInvalidError as error:
            reason = str(error)
            if reason not in {"tool_not_allowed", "path_denied", "path_protected"}:
                reason = "invalid_arguments"
            raise _AdmissionDeniedError(reason, detail=getattr(error, "glob", None)) from error

        if spec.mcp_server_id is not None:
            current = self.registry.get(tool_id)
            server = mcp_store.get_server(self.database, spec.mcp_server_id)
            if current is not spec or server is None or not server.enabled:
                raise _AdmissionDeniedError("mcp_server_removed")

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
                        and not self._grant_backed(action_id)
                    )
                ):
                    raise ValueError
            except (ValueError, tasks.ActionNotFound) as error:
                raise _AdmissionDeniedError("external_action_not_authorized") from error

        return spec, validated

    def _grant_backed(self, action_id: str) -> bool:
        """Whether a standing grant authorized this action at dispatch time.

        The standing path's admission check (§0.2, §3). It reads the durable
        `grant_usage` row rather than re-deciding: authority was resolved and
        budgeted inside the dispatch transaction, and re-evaluating it here
        could admit a call the transaction refused. A revoked or suspended
        grant cannot retroactively un-authorize an action already disclosed —
        §5.1 says in-flight matched actions are unaffected — so the row's
        existence is the whole question.
        """
        return grant_store.usage_for_action(self.database, action_id) is not None

    async def _run_local(
        self,
        spec: ToolSpec,
        validated: dict[str, Any],
        root: Path,
        protected: tuple[str, ...] = (),
    ) -> Any:
        """Run a builtin against ``root`` -- the same root `prepare` validated
        the arguments against. Handing the handler `self.workspace` while
        validation used a project root is how a confined path lands in the
        wrong tree, so the root is passed, never re-derived."""
        cancellation = threading.Event()
        token = set_cancellation_event(cancellation)
        # From the durable project row, never from the model: `run_command`
        # binds these read-only so a command cannot write what `edit_file` is
        # refused (§6.2, §6.4).
        protected_token = set_protected_paths(protected)
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(spec.handler, root, validated),
                timeout=spec.timeout_s,
            )
        finally:
            # Cancelling an asyncio.to_thread await does not stop its worker
            # thread. Bounded builtins poll this signal and stop promptly
            # after the gateway deadline.
            cancellation.set()
            reset_cancellation_event(token)
            reset_protected_paths(protected_token)

    async def _dispatch(
        self,
        spec: ToolSpec,
        validated: dict[str, Any],
        *,
        trace_id: str,
        session_id: str | None,
        action_id: str | None,
        task_id: str | None,
        idempotency_key: str | None,
        root: Path,
        protected: tuple[str, ...] = (),
    ) -> Any:
        """Run an admitted call, local or external, under the spec's deadline."""
        if spec.side_effect_level != "external":
            return await self._run_local(spec, validated, root, protected)
        if spec.receipt_class == "fire_and_forget":
            if action_id is None:
                raise ValueError("fire_and_forget requires a durable action")
            if not tasks.record_send_attempt(self.database, action_id, trace_id=trace_id):
                raise ValueError("send attempt is already ambiguous")
        return await asyncio.wait_for(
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

    def _fail(
        self,
        tool_id: str,
        error: Exception,
        *,
        trace_id: str,
        session_id: str | None,
        task_id: str | None = None,
    ) -> ToolResult:
        reason = _failure_reason(error)
        self._event(
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
            event_type="tool_failed",
            payload={"reason": reason, "tool_id": tool_id},
        )
        if reason == "mcp_unsupported_server_request":
            self._event(
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                event_type="mcp_unsupported_server_request",
                payload={"tool_id": tool_id},
            )
        return ToolResult(ok=False, tool_id=tool_id, error=reason)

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
        # One lookup, one decision, threaded through both halves of the call:
        # admission validates paths against this root and dispatch executes
        # against the same one. Deriving it twice is how they drift.
        try:
            policy = self.path_policy(task_id)
        except ProjectDisabledError:
            return self._deny(tool_id, "project_disabled", trace_id, session_id, task_id=task_id)
        try:
            spec, validated = self._admit(
                tool_id,
                arguments,
                allowed_tools=allowed_tools,
                action_id=action_id,
                task_id=task_id,
                idempotency_key=idempotency_key,
                policy=policy,
            )
        except _AdmissionDeniedError as denial:
            return self._deny(
                tool_id,
                denial.reason,
                trace_id,
                session_id,
                task_id=task_id,
                detail=denial.detail,
            )

        self._event(
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
            event_type="tool_started",
            payload={"tool_id": tool_id},
        )
        try:
            output = await self._dispatch(
                spec,
                validated,
                trace_id=trace_id,
                session_id=session_id,
                action_id=action_id,
                task_id=task_id,
                idempotency_key=idempotency_key,
                root=policy.root,
                protected=policy.protected,
            )
        except Exception as error:
            return self._fail(
                tool_id, error, trace_id=trace_id, session_id=session_id, task_id=task_id
            )

        normalized = observation.normalize(
            output,
            output_limit_bytes=spec.output_limit_bytes,
            max_redactions=self.max_observation_redactions,
            external=spec.side_effect_level == "external",
        )
        if normalized.redaction_count:
            self._event(
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                event_type="tool_tokens_redacted",
                payload={
                    "tool_id": tool_id,
                    "count": normalized.redaction_count,
                    "patterns": sorted(set(normalized.redaction_patterns)),
                },
            )
        self._event(
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
            event_type="tool_failed" if normalized.failure_reason else "tool_completed",
            payload=(
                {"reason": normalized.failure_reason, "tool_id": tool_id}
                if normalized.failure_reason
                else {"tool_id": tool_id, "truncated": normalized.truncated}
            ),
        )
        return ToolResult(
            ok=normalized.ok,
            tool_id=tool_id,
            output=normalized.output,
            truncated=normalized.truncated,
            error=normalized.failure_reason,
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
            return await self._execute_mcp(
                spec,
                request,
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
            )
        if not isinstance(request, ExternalRequest):
            raise TypeError("external handler must return ExternalRequest or McpRequest")
        return await self._execute_http(
            spec,
            request,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
        )

    async def _execute_mcp(
        self,
        spec: ToolSpec,
        request: McpRequest,
        *,
        trace_id: str,
        session_id: str | None,
        task_id: str | None,
    ) -> Any:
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
        if spec.tool_id == _GMAIL_LISTING_TOOL_ID:
            envelope, count, patterns = redact_gmail_listing_fields(envelope)
            if count:
                self._event(
                    trace_id=trace_id,
                    session_id=session_id,
                    task_id=task_id,
                    event_type="tool_tokens_redacted",
                    payload={
                        "tool_id": spec.tool_id,
                        "count": count,
                        "patterns": sorted(set(patterns)),
                    },
                )
        return self._scrub_and_filter(
            envelope,
            credential,
            spec=spec,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
            empty_key="mcp_result",
            extra_empty_fields={"_mcp_tool_error": result.is_error},
        )

    async def _execute_http(
        self,
        spec: ToolSpec,
        request: ExternalRequest,
        *,
        trace_id: str,
        session_id: str | None,
        task_id: str | None,
    ) -> Any:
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
        return self._scrub_and_filter(
            output,
            credential,
            spec=spec,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
            empty_key="body",
            extra_empty_fields={"status_code": response.status_code},
        )

    def _scrub_and_filter(
        self,
        output: Any,
        credential: str | None,
        *,
        spec: ToolSpec,
        trace_id: str,
        session_id: str | None,
        task_id: str | None,
        empty_key: str,
        extra_empty_fields: dict[str, Any] | None = None,
    ) -> Any:
        if credential:
            serialized = json.dumps(output, ensure_ascii=False, default=str).replace(
                credential, "[REDACTED]"
            )
            output = json.loads(serialized)
        # A credential inside one results[] item costs that item, not the tool:
        # the dirty item is dropped before the envelope scan so clean siblings
        # stay usable evidence. An item whose only hits are hashed URL paths is
        # kept with those spans redacted — nothing detector-matched is ever
        # returned either way, but a CDN asset no longer costs the result it
        # was printed in.
        scrubbed = drop_redacted_results(output, max_redactions=self.max_observation_redactions)
        self._audit_results_filter(
            scrubbed,
            tool_id=spec.tool_id,
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
        )
        if scrubbed.dropped and results_are_empty(scrubbed.output.get(empty_key)):
            return {
                "redacted": True,
                "secret_pattern": scrubbed.dropped_patterns[0],
                **(extra_empty_fields or {}),
            }
        # Unconditional: items kept through an in-place redaction change the
        # envelope without dropping anything, and returning the original
        # here would hand the model back the text just scrubbed out of it.
        return scrubbed.output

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
        if (
            spec.confirmation_policy == "always"
            and (not action.requires_confirmation or action.confirmed_at is None)
            and not self._grant_backed(action.action_id)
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
        # Evidence is durable — it is written into the receipt — so it passes
        # the same last gate as any other tool observation: secrets scrubbed,
        # size capped. The verdict is read from the raw answer above first,
        # because normalization may legitimately replace the very body it was
        # read from, and whether a transcript carries a credential is not
        # evidence about whether the effect happened.
        normalized = observation.normalize(
            output,
            output_limit_bytes=spec.output_limit_bytes,
            max_redactions=self.max_observation_redactions,
            external=spec.side_effect_level == "external",
        )
        if normalized.redaction_count:
            self._event(
                trace_id=trace_id,
                session_id=session_id,
                task_id=action.task_id,
                event_type="tool_tokens_redacted",
                payload={
                    "tool_id": action.tool_id,
                    "count": normalized.redaction_count,
                    "patterns": sorted(set(normalized.redaction_patterns)),
                    "stage": "reconciliation",
                },
            )
        self._event(
            trace_id=trace_id,
            session_id=session_id,
            event_type="reconciliation_resolved",
            payload={
                "action_id": action.action_id,
                "tool_id": action.tool_id,
                "verdict": verdict,
                "evidence_redactions": normalized.redaction_count,
                "evidence_truncated": normalized.truncated,
            },
        )
        return {"verdict": verdict, "evidence": normalized.output}

    def _audit_results_filter(
        self,
        scrubbed: ResultsFilter,
        *,
        tool_id: str,
        trace_id: str,
        session_id: str | None,
        task_id: str | None,
    ) -> None:
        """Record both halves of a results[] scrub.

        The dropped items and the hits inside kept ones are different facts and
        neither implies the other. A kept item arrives at `normalize` already
        clean, so its redaction would go unrecorded if this did not state it.
        """
        if scrubbed.dropped:
            self._event(
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                event_type="tool_result_redacted",
                payload={
                    "tool_id": tool_id,
                    "dropped": scrubbed.dropped,
                    "patterns": sorted(set(scrubbed.dropped_patterns)),
                },
            )
        if scrubbed.redacted:
            self._event(
                trace_id=trace_id,
                session_id=session_id,
                task_id=task_id,
                event_type="tool_tokens_redacted",
                payload={
                    "tool_id": tool_id,
                    "count": scrubbed.redacted,
                    "patterns": sorted(set(scrubbed.redacted_patterns)),
                },
            )

    def _deny(
        self,
        tool_id: str,
        reason: str,
        trace_id: str,
        session_id: str | None,
        *,
        task_id: str | None = None,
        detail: str | None = None,
    ) -> ToolResult:
        payload: dict[str, Any] = {"reason": reason, "tool_id": tool_id}
        if detail is not None:
            payload["protected_glob"] = detail
        self._event(
            trace_id=trace_id,
            session_id=session_id,
            task_id=task_id,
            event_type="tool_denied",
            payload=payload,
        )
        return ToolResult(ok=False, tool_id=tool_id, error=reason)
