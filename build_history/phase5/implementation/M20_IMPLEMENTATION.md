# M20 Implementation: Dynamic Registry and Gateway-Mediated MCP Execution

*Backfilled 2026-07-18 from commit `58049ca`, `PROGRESS.md`, and
`tests/m20/`, per the build_history workflow rule added after Phase 5
completed.*

## Purpose

M20 connects discovery to execution while keeping the gateway the sole
executor: discovered tools become registry entries the agent can select, but
every call still passes the same disclosure, confirmation, credential, and
egress machinery as first-party tools.

## Implementation

- Discovery registers valid server tools only into a reserved dynamic
  registry partition as `mcp.<server>.<tool>`; they cannot shadow first-party
  capabilities, and each server's tool set swaps atomically — never a
  half-updated view.
- Definitions are C0-stripped, provenance-prefixed (`[mcp:<server>]`),
  length-capped, reduced to the local validator's safe schema subset, and
  snapshot-hashed. Drift forfeits any relaxed policy and atomically reverts
  the tool to always-confirmed transactional defaults before the registry
  swap.
- MCP handlers only build `McpRequest` values. The gateway re-checks
  registration plus enabled durable server state at execution, binds the
  existing disclosure/confirmation record, fetches credentials by reference,
  executes HTTP through the exact-host SSRF-guarded egress boundary (via
  `MCPHTTPTransport`) or direct-argv stdio, redacts secrets, caps results,
  and maps transport and `isError` failures.
- Same-server idempotency-key verification supports the operator-override
  `verifiable` receipt class; unverifiable interrupted MCP actions route to
  the user (`external_ambiguity_routed`) and never retry.

## Safety Boundaries

Registration is not authority: the gateway re-derives every permission from
durable state at execution time, so a removed or disabled server fails closed
between dispatch and execute. Hostile descriptions and schemas are capped and
provenance-marked before the model ever sees them.

## Definition of Done

Six M20 tests: sanitized deny-biased namespaced discovery, confirmed
execution with tool-error mapping, removal-between-dispatch-and-execute
failing closed, verifiable-policy same-server idempotency lookup,
transactional pending-action routing on recovery, and hostile
description/schema capping with provenance marks. All 320 offline tests
green at the milestone; Ruff lint and format clean.
