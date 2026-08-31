"""Tool registration and dependency-free JSON-schema subset validation."""

from __future__ import annotations

import copy
import hashlib
import threading
from collections.abc import Callable
from contextvars import ContextVar, Token
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ToolHandler = Callable[[Path, dict[str, Any]], Any]
VerifyHandler = Callable[[Path, dict[str, Any]], Any]
_CANCELLATION_EVENT: ContextVar[threading.Event | None] = ContextVar(
    "tool_cancellation_event", default=None
)


def set_cancellation_event(event: threading.Event) -> Token:
    """Install the cooperative cancellation signal copied into a tool thread."""
    return _CANCELLATION_EVENT.set(event)


def reset_cancellation_event(token: Token) -> None:
    _CANCELLATION_EVENT.reset(token)


# The project's write-denied globs, for the one handler that needs them. It
# travels the same way the cancellation signal does -- a contextvar the gateway
# sets and `asyncio.to_thread` copies -- rather than as a handler argument,
# because every other builtin takes `(root, arguments)` and widening that
# signature for one tool would put an unused parameter on all of them.
#
# It is set by the gateway from the durable project row, never by the model:
# `run_command`'s schema is `additionalProperties: False` and has no field for
# it, so a command cannot name or narrow its own read-only set.
_PROTECTED_PATHS: ContextVar[tuple[str, ...]] = ContextVar("tool_protected_paths", default=())


def set_protected_paths(paths: tuple[str, ...]) -> Token:
    return _PROTECTED_PATHS.set(paths)


def reset_protected_paths(token: Token) -> None:
    _PROTECTED_PATHS.reset(token)


def protected_paths() -> tuple[str, ...]:
    return _PROTECTED_PATHS.get()


def check_cancelled() -> None:
    event = _CANCELLATION_EVENT.get()
    if event is not None and event.is_set():
        raise TimeoutError("tool execution cancelled")


class ToolRegistrationError(ValueError):
    pass


class ArgumentsInvalidError(ValueError):
    pass


# What a builtin may say about an input it cannot use. Closed on purpose: the
# gateway used to flatten every exception to `execution_error`, which hid these
# reasons but also kept exception text — filesystem paths, provider bodies —
# out of model-visible output. Keeping the vocabulary rather than the message
# preserves the second property while restoring the first. A reason absent from
# this set is flattened, so adding one is a deliberate edit here.
TOOL_INPUT_REASONS = frozenset(
    {
        "directory_not_found",
        "duplicate_path_in_patch",
        "duration_out_of_range",
        # Phase 13 §6.3. `edit_match_not_unique` covers "more than one match"
        # and "not the number you said you expected" alike: both mean the model
        # does not know which text it is changing, and both are fixed the same
        # way — quote more surrounding lines. `apply_patch` reuses both reasons
        # for the same fault, hunk by hunk, rather than inventing patch-specific
        # names for an identical cause.
        "edit_match_not_unique",
        "edit_no_change",
        "edit_no_match",
        "empty_patch",
        "exponent_too_large",
        "expression_too_complex",
        "file_already_exists",
        "file_not_found",
        "file_too_large",
        "invalid_expression",
        "invalid_line_range",
        # No parser detail — a marker-format fault could otherwise echo
        # attacker- or model-authored patch text back into a receipt.
        "invalid_patch_format",
        # No `re.error` text, which echoes the pattern back — a closed reason
        # is the contract, not the compiler's message.
        "invalid_regex",
        "invalid_time",
        "invalid_timestamp",
        "invalid_timezone",
        "invalid_weekday",
        "not_a_directory",
        "not_a_file",
        "result_out_of_range",
        "timestamp_out_of_range",
        "timezone_required",
        "unsupported_expression",
    }
)


class ToolInputError(ValueError):
    """An input fault a caller can correct, named from `TOOL_INPUT_REASONS`."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ToolSpec:
    tool_id: str
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler
    timeout_s: float = 3.0
    output_limit_bytes: int = 200_000
    receipt_class: str = "transactional"
    side_effect_level: str = "none"
    confirmation_policy: str = "not_required"
    provider: str | None = None
    hosts: tuple[str, ...] = ()
    data_categories: tuple[str, ...] = ()
    verify: VerifyHandler | None = None
    max_retries: int = 1
    credential_required: bool = False
    credential_id: str | None = None
    mcp_server_id: str | None = None
    mcp_tool_name: str | None = None
    mcp_verify_tool: str | None = None
    mcp_verify_key_param: str | None = None
    generated_id_params: tuple[str, ...] = ()
    memory_distillation: str | None = None
    # Parallel execution is an explicit capability grant, never inferred from
    # a read-only-looking schema or an MCP annotation. The graph admits only
    # tools carrying this flag and the registry rejects unsafe combinations.
    parallel_safe: bool = False
    # Whether this external tool only reads. `side_effect_level` cannot answer
    # that: it separates external from local from none, and a search and a
    # calendar write are both "external". Plan validation's *gate-placement*
    # rule — an asserted criterion can ratify a mutation but never prevent one
    # — has no work to do on a step that cannot mutate anything, and refusing
    # those plans killed two of five weather tasks at planning on 2026-08-17
    # (BUILD_SPEC_PHASE4 §0.2, DECISIONS.md). Declared here in the same shape
    # as `parallel_safe`, never inferred from a name, a schema, or a provider
    # annotation, and it relaxes that one rule and nothing else: verifiability,
    # confirmation, disclosure, checkpointing, and dispatch preconditions all
    # still key off `side_effect_level`.
    external_read_only: bool = False

    def disclosure(self, *, host: str | None = None, opt_in_source: str) -> dict[str, object]:
        selected_host = host or (self.hosts[0] if self.hosts else None)
        if (
            self.side_effect_level != "external"
            or self.provider is None
            or selected_host not in self.hosts
        ):
            raise ValueError("invalid external disclosure")
        return {
            "tool_id": self.tool_id,
            "provider": self.provider,
            "host": selected_host,
            "data_categories": list(self.data_categories),
            "opt_in_source": opt_in_source,
        }

    def public_schema(self) -> dict[str, object]:
        schema = copy.deepcopy(self.input_schema)
        properties = schema.get("properties", {})
        for name in self.generated_id_params:
            properties.pop(name, None)
        if isinstance(schema.get("required"), list):
            required = [name for name in schema["required"] if name not in self.generated_id_params]
            if required:
                schema["required"] = required
            else:
                schema.pop("required")
        for field in schema.get("properties", {}).values():
            field.pop("maxUtf8Bytes", None)
            field.pop("x-nous-generated", None)
        return {
            "tool_id": self.tool_id,
            "description": self.description,
            "input_schema": schema,
            "side_effect_level": self.side_effect_level,
            "confirmation_policy": self.confirmation_policy,
            "parallel_safe": self.parallel_safe,
        }


class ToolRegistry:
    def __init__(self, *, allowed_hosts: set[str] | frozenset[str] | None = None) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self._dynamic: set[str] = set()
        self.allowed_hosts = frozenset(allowed_hosts or ())

    def register(self, spec: ToolSpec) -> None:
        if spec.tool_id.startswith("mcp."):
            raise ToolRegistrationError("reserved mcp namespace")
        self._register(spec, dynamic=False)

    def _register(self, spec: ToolSpec, *, dynamic: bool) -> None:
        if spec.tool_id in self._tools:
            raise ToolRegistrationError(f"duplicate tool: {spec.tool_id}")
        if spec.receipt_class not in {"transactional", "verifiable", "fire_and_forget"}:
            raise ToolRegistrationError(f"invalid receipt class for {spec.tool_id}")
        if spec.timeout_s <= 0 or spec.output_limit_bytes <= 0:
            raise ToolRegistrationError(f"invalid limits for {spec.tool_id}")
        if spec.side_effect_level not in {"none", "local_reversible", "external"}:
            raise ToolRegistrationError(f"invalid side-effect level for {spec.tool_id}")
        if spec.confirmation_policy not in {
            "not_required",
            "required_when_overwriting",
            "always",
        }:
            raise ToolRegistrationError(f"invalid confirmation policy for {spec.tool_id}")
        if spec.side_effect_level == "external":
            if not spec.provider or not spec.hosts or not spec.data_categories:
                raise ToolRegistrationError(f"missing disclosure for {spec.tool_id}")
            if not dynamic and any(host not in self.allowed_hosts for host in spec.hosts):
                raise ToolRegistrationError(f"host_not_allowlisted:{spec.tool_id}")
        elif spec.provider or spec.hosts or spec.data_categories:
            raise ToolRegistrationError(f"disclosure on non-external tool: {spec.tool_id}")
        if spec.receipt_class == "verifiable" and spec.side_effect_level == "external":
            if spec.verify is None:
                raise ToolRegistrationError(f"verify handler required for {spec.tool_id}")
        if spec.receipt_class == "fire_and_forget":
            if dynamic:
                raise ToolRegistrationError("fire_and_forget MCP tools are forbidden")
            if spec.confirmation_policy != "always":
                raise ToolRegistrationError("fire_and_forget requires always confirmation")
            object.__setattr__(spec, "max_retries", 0)
        if len(set(spec.generated_id_params)) != len(spec.generated_id_params):
            raise ToolRegistrationError(f"duplicate generated argument for {spec.tool_id}")
        if spec.memory_distillation not in {None, "calendar_event"}:
            raise ToolRegistrationError(f"invalid memory distillation for {spec.tool_id}")
        if spec.external_read_only and spec.side_effect_level != "external":
            # Off the external level the flag would be a second classification
            # beside `side_effect_level` with nothing to add: `none` never
            # reaches the gate rule, and `local_reversible` is a mutation by
            # definition. Two overlapping classifications drift.
            raise ToolRegistrationError(f"read-only is external-only for {spec.tool_id}")
        if spec.parallel_safe:
            # An MCP tool reaches this flag only through an operator policy
            # bound to an acknowledged snapshot (DECISIONS.md 2026-08-08);
            # `readOnlyHint` still grants nothing. No second allowlist guards
            # it here, because one would be a second thing to drift: an MCP
            # tool with no policy registers at `confirmation_policy: "always"`,
            # which the check below already refuses.
            if (
                spec.confirmation_policy != "not_required"
                or spec.receipt_class == "fire_and_forget"
                or spec.side_effect_level == "local_reversible"
                or spec.generated_id_params
                or spec.memory_distillation is not None
            ):
                raise ToolRegistrationError(f"unsafe parallel tool: {spec.tool_id}")
        properties = spec.input_schema.get("properties", {})
        required = spec.input_schema.get("required", [])
        for name in spec.generated_id_params:
            field = properties.get(name)
            if (
                not isinstance(field, dict)
                or field.get("format") != "base32hex_id"
                or field.get("x-nous-generated") != "idempotency-sha256-hex-32"
                or name not in required
            ):
                raise ToolRegistrationError(f"invalid generated argument for {spec.tool_id}")
        self._tools[spec.tool_id] = spec
        if dynamic:
            self._dynamic.add(spec.tool_id)

    def register_dynamic(self, server_name: str, spec: ToolSpec) -> None:
        if not spec.tool_id.startswith(f"mcp.{server_name}."):
            raise ToolRegistrationError("invalid MCP namespace")
        if spec.mcp_server_id is None or spec.mcp_tool_name is None:
            raise ToolRegistrationError("missing MCP identity")
        self._register(spec, dynamic=True)

    def unregister(self, tool_id: str) -> None:
        if tool_id not in self._dynamic:
            raise ToolRegistrationError("only dynamic tools can be unregistered")
        self._dynamic.remove(tool_id)
        self._tools.pop(tool_id, None)

    def swap_dynamic(self, server_name: str, specs: list[ToolSpec]) -> None:
        prefix = f"mcp.{server_name}."
        old = {tool_id: spec for tool_id, spec in self._tools.items() if tool_id.startswith(prefix)}
        for tool_id in old:
            self._tools.pop(tool_id)
            self._dynamic.discard(tool_id)
        try:
            for spec in specs:
                self.register_dynamic(server_name, spec)
        except Exception:
            for tool_id in list(self._tools):
                if tool_id.startswith(prefix):
                    self._tools.pop(tool_id)
                    self._dynamic.discard(tool_id)
            self._tools.update(old)
            self._dynamic.update(old)
            raise

    def get(self, tool_id: str) -> ToolSpec | None:
        return self._tools.get(tool_id)

    def tool_ids(self) -> list[str]:
        return sorted(self._tools)

    def dynamic_tool_ids(self) -> list[str]:
        """MCP-registered tool ids, per the registry's own dynamic set.

        Never derived by sniffing the `mcp.` prefix at a call site — the
        registry is the one place that knows which tools it registered
        dynamically, and a second definition of "dynamic" would drift.
        """
        return sorted(self._dynamic)

    def schemas(self, tool_ids: list[str]) -> list[dict[str, object]]:
        return [
            self._tools[tool_id].public_schema() for tool_id in tool_ids if tool_id in self._tools
        ]

    def capability_catalog(
        self, *, allowed_tools: set[str], scope: set[str] | None = None
    ) -> list[dict[str, object]]:
        """Describe registered capabilities without granting execution authority.

        `scope`, when given, filters entries to `tool_id in scope`; it never
        grants authority — `available_for_current_goal` is still computed from
        `allowed_tools` alone. An id in `scope` that is not registered (an MCP
        withdrawal between planning and the iteration) is silently ignored.
        """
        return [
            {
                "tool_id": tool_id,
                "description": spec.description,
                "available_for_current_goal": tool_id in allowed_tools,
                "side_effect_level": spec.side_effect_level,
                "confirmation_policy": spec.confirmation_policy,
                "receipt_class": spec.receipt_class,
                "parallel_safe": spec.parallel_safe,
            }
            for tool_id, spec in sorted(self._tools.items())
            if scope is None or tool_id in scope
        ]

    def validate(
        self, tool_id: str, arguments: object, *, allow_generated: bool = False
    ) -> dict[str, Any]:
        spec = self.get(tool_id)
        if spec is None:
            raise ArgumentsInvalidError("unknown_tool")
        if not isinstance(arguments, dict):
            raise ArgumentsInvalidError("arguments_not_object")
        if not allow_generated:
            supplied = set(arguments) & set(spec.generated_id_params)
            if supplied:
                raise ArgumentsInvalidError(f"generated_argument:{sorted(supplied)[0]}")
        schema = spec.input_schema
        required = schema.get("required", [])
        for name in required:
            if not allow_generated and name in spec.generated_id_params:
                continue
            if name not in arguments:
                raise ArgumentsInvalidError(f"missing_argument:{name}")
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            unknown = set(arguments) - set(properties)
            if unknown:
                raise ArgumentsInvalidError(f"unknown_argument:{sorted(unknown)[0]}")
        for name, value in arguments.items():
            field = properties.get(name)
            if field is None:
                continue
            expected = field.get("type")
            if expected == "string" and not isinstance(value, str):
                raise ArgumentsInvalidError(f"wrong_type:{name}")
            if expected == "integer" and (not isinstance(value, int) or isinstance(value, bool)):
                raise ArgumentsInvalidError(f"wrong_type:{name}")
            if "maxLength" in field and isinstance(value, str) and len(value) > field["maxLength"]:
                raise ArgumentsInvalidError(f"too_long:{name}")
            if (
                "maxUtf8Bytes" in field
                and isinstance(value, str)
                and len(value.encode("utf-8")) > field["maxUtf8Bytes"]
            ):
                raise ArgumentsInvalidError(f"too_large:{name}")
            if "enum" in field and value not in field["enum"]:
                raise ArgumentsInvalidError(f"invalid_value:{name}")
            if field.get("format") == "https_url" and isinstance(value, str):
                parsed = urlsplit(value)
                if parsed.scheme != "https" or not parsed.hostname:
                    raise ArgumentsInvalidError(f"invalid_url:{name}")
            if field.get("format") == "base32hex_id" and isinstance(value, str):
                if not (5 <= len(value) <= 1024) or any(
                    character not in "0123456789abcdefghijklmnopqrstuv" for character in value
                ):
                    raise ArgumentsInvalidError(f"invalid_value:{name}")
        return dict(arguments)

    def bind_idempotency_arguments(
        self, tool_id: str, arguments: object, idempotency_key: str
    ) -> dict[str, Any]:
        """Add infrastructure-owned provider IDs before durable dispatch."""
        spec = self.get(tool_id)
        if spec is None:
            raise ArgumentsInvalidError("unknown_tool")
        values = self.validate(tool_id, arguments)
        if spec.generated_id_params and not idempotency_key:
            raise ArgumentsInvalidError("idempotency_key_required")
        for name in spec.generated_id_params:
            material = f"{tool_id}\0{name}\0{idempotency_key}".encode()
            values[name] = hashlib.sha256(material).hexdigest()[:32]
        return self.validate(tool_id, values, allow_generated=True)
