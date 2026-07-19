# M18 Implementation: MCP Client and Lifecycle Manager

*Backfilled 2026-07-18 from commit `5d7be7e` (and the transport-verification
follow-up `22bf7f2`), `PROGRESS.md`, and `tests/m18/`, per the build_history
workflow rule added after Phase 5 completed.*

## Purpose

M18 establishes the SDK session boundary: everything that speaks the MCP
protocol lives in `harness/mcp/`, behind types the rest of the harness can
hold without importing the SDK.

## Implementation

- `harness/mcp/client.py`: `MCPClient` wraps one official-SDK session with
  Streamable HTTP and direct-argv stdio transports, protocol-version
  validation on connect, `list_tools` discovery, `call_tool` with
  structured-content preference, non-text omission accounting, and `isError`
  preservation; `reconnect` and `tools/list_changed` notification handling;
  explicit refusal of server-initiated sampling, elicitation, and roots
  requests. `McpRequest`, `MCPTool`, and `MCPCallResult` are the plain value
  types handed outward.
- Stdio spawns start with an operator-only environment (the SDK's inherited
  keys explicitly blanked), a per-server working directory, process-tree
  shutdown through the SDK, and a secret-scanned `CappedStderr` sink with a
  hard byte limit.
- `harness/mcp/manager.py`: `ServerConfig` (validated HTTPS/absolute-path
  constructors) and `MCPManager` owning connect/disconnect/reconnect/shutdown
  with secret-free lifecycle audit events.
- `[mcp]` configuration ships disabled; `mcp>=1.27,<2` is the one approved
  dependency, and an import scan confines it to `harness/mcp/`.

## Safety Boundaries

No persistence, no registry integration, no gateway path yet — the client can
be constructed and driven only by tests at this milestone. Server-initiated
capability requests are refused rather than ignored, stderr is capped and
secret-scanned before any logging, and stdio environments contain only what
the operator configured.

## Definition of Done

Nine M18 tests: handshake/discovery with plain and structured results, error
results with change notification and reconnect, protocol-mismatch and
server-request refusal, stdio configuration (absolute path, no shell, clean
environment, capped stderr), manager lifecycle, the disabled-by-default and
SDK-import-boundary checks, and — added by `22bf7f2` — real official-SDK
Streamable HTTP parsing in both JSON and SSE framings plus a real
clean-environment stdio spawn and shutdown. Whole-suite results recorded at
M21 (329 offline tests, Ruff clean).
