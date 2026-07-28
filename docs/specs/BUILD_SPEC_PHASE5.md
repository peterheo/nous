# BUILD_SPEC_PHASE5 — General MCP Client (v1)

This is the normative build specification for Phase 5: a general Model
Context Protocol client that lets the operator attach external MCP
servers at runtime and have their tools appear to the model as ordinary
gateway-mediated tools. `BUILD_SPEC.md`, `BUILD_SPEC_PHASE3.md`, and
`BUILD_SPEC_PHASE4.md` remain normative for what they built; where this
file and any prior text differ ON MCP SCOPE ONLY, THIS FILE WINS. The
stop lines this file rewrites are named exhaustively in §0.2; every
stop line not named there remains in force.

Requirement keywords: MUST / MUST NOT are hard requirements. SHOULD is a
default you may deviate from only with a written note in `DECISIONS.md`.

---

## 0. Entry Gate, Provenance, and Ground Rules

**Entry gate (MUST).** Implementation (M18) MUST NOT begin until:

1. M13–M16 remain green alongside the entire prior suite, and
   `PHASE4_GATES.md` is green (0 unauthorized external calls,
   0 duplicate sends, 100% confirmation enforcement, disclosure
   coverage complete, 0 credential-leak hits).
2. The M17 governance record is complete: this file, the three
   `DECISIONS.md` entries dated 2026-07-18 (stop-line rewrite,
   dependency amendment, receipt-class rule), the four `RISKS.md`
   rows, and the `CLAUDE.md` authority/workflow amendments.

**Provenance (recorded, not negotiable later).** Phase 5 is a deliberate
authority decision by the project owner, not a §7-style metric-triggered
activation. The Part II discipline ("every addition must show a metric
it improves") is knowingly not the justification here; the justification
is a product goal — extensibility without a bespoke provider service per
integration — chosen with the stop-line rationale explicitly reviewed.
This paragraph exists so a future reader cannot mistake Phase 5 for
evidence that the §7 protocol was abandoned: it survives intact for
every §7 item (§7 of `BUILD_SPEC_PHASE4.md` is untouched by this file).

**Ground rules.** Rules of `BUILD_SPEC.md` §0 apply unchanged. The
dependency allowlist gains exactly one package (§2). Landing is dormant:
`[mcp].enabled` defaults to `false` and the shipped database contains
zero server rows.

### 0.1 What survives unchanged (MUST)

- Model proposes, infrastructure decides: the model can call registered
  tools; it can never see, name, add, enable, or configure a server,
  host, command, or policy. There is no model-facing management surface.
- Confirmation binding (`tool_id`, `arguments_hash`, disclosure) and its
  re-gating on any change; the `external_calls` disclosure row before
  network I/O; the §6.4 rule that disclosures come from the registry
  entry and durable dispatch record, never model output.
- Credential isolation (§6.2 of Phase 4), the secrets detector over
  every observation and receipt, per-tool output caps and deadlines,
  append-only audit events.
- The static `[egress]` allowlist semantics for the three ratified
  tools; `web_search`, `web_fetch`, `create_reminder`, and all builtin
  tools are untouched by this phase.
- All ten prior transaction contracts.

### 0.2 Stop-line amendments (exhaustive)

Named by their full bullets, amended as stated and no further:

- `BUILD_SPEC_PHASE4.md` §9: "Wildcard or pattern egress allowlists;
  hot-reloading the allowlist." — AMENDED: MCP server hosts form a
  separate, runtime-mutable allowlist partition stored in `mcp_servers`
  and changed only through the authenticated operator management
  surface (§6.1). Hot mutation of that partition is legal. Wildcard or
  pattern entries remain forbidden everywhere, including the partition.
  The `[egress].allowed_hosts` static list keeps its config-plus-restart
  contract for everything else.
- `BUILD_SPEC_PHASE4.md` §6.3: "No context content — retrieved memory,
  tool output, or model text — can name a host into the allowlist; it
  is config plus restart, only." — AMENDED to: no context content can
  name a host, command, or server into ANY allowlist or the server
  store; MCP server mutations are operator-surface plus audit, only.
  The prohibition on context-sourced authority is retained verbatim;
  only the restart requirement is relaxed, and only for the partition.
- `BUILD_SPEC_PHASE4.md` §9: "Browser automation; arbitrary
  code-execution tools; shell egress." — NARROWED: the harness MAY
  spawn stdio MCP server processes whose absolute command path and
  argv were entered by the operator through the management surface
  (§6.4). Model-requested execution of any command remains forbidden;
  browser automation and shell egress remain forbidden in full.
- `BUILD_SPEC_PHASE4.md` §6.5 (closed production tool list) — AMENDED:
  the closed set moves up one level, from tools to servers. Attaching a
  server is the ratification act, performed by the operator with the
  server's purpose recorded; that server's discovered tools then
  auto-register under the `mcp.` namespace with the default policies of
  §6.2. The three ratified first-party tools and the fire-and-forget
  test fixture rules are unchanged.

Every other stop line in all three prior specs remains in force,
including: payment/financial/account-creation actions; autonomous
egress outside a task action; credential values outside the gateway's
execution scope; every §7 item without its recorded trigger.

---

## 1. What Is Being Built

A general MCP client: operator attaches servers (Streamable HTTP or
stdio) at runtime; the manager connects, performs the MCP handshake,
discovers tools via `tools/list`, and registers them dynamically in the
tool registry under namespaced ids with deny-biased default policies;
the model calls them like any tool, through the existing gateway with
confirmation, disclosure, secrets scanning, caps, and receipts intact;
`tools/list_changed` re-discovers live; removal unregisters live. An
operator CLI and local API manage the lifecycle; every mutation is
audited. Ships dormant.

---

## 2. Pinned Stack

One addition to the `BUILD_SPEC.md` §2 allowlist, recorded in
`DECISIONS.md` (2026-07-18): `mcp` (the official Model Context Protocol
Python SDK). Rationale: stdio framing, Streamable HTTP with SSE,
session lifecycle, and change notifications are ~1k lines of protocol
plumbing best owned by the protocol's maintainers. Import boundary:
`mcp` is importable ONLY under `harness/mcp/`; an import anywhere else
is a review error, enforced by a test (same pattern as
`tools/credentials.py`). Everything else is unchanged; tests keep
`httpx.MockTransport`-style fakes and MUST NOT require a live server.

---

## 3. Repository Layout (additions only)

```text
harness/
  mcp/
    client.py     # one server session: connect, handshake, list, call
    manager.py    # lifecycle, discovery, registry sync, drift, events
  store/
    mcp.py        # all SQL for the three new tables
    migrations/0004_mcp.sql
  cli/
    mcp.py        # operator CLI (thin client over the local API)
tests/
  m18/ ... m21/
```

`harness/api/app.py` gains local-only `/mcp/servers*` routes.
`harness/tools/registry.py` gains a dynamic namespaced partition and
`unregister`. `harness/tools/gateway.py` gains the `McpRequest` branch.

---

## 4. Configuration (additions to `config.toml`)

Deploy-time defaults only. Servers and per-tool policies are runtime
state and live in the database (that is the operative half of the §0.2
amendment); they MUST NOT appear in `config.toml`.

```toml
[mcp]
enabled = false               # master switch; false = no connections,
                              # no registrations, routes return 409
default_timeout_s = 30.0
default_output_limit_bytes = 200000
max_tools_per_server = 64     # discovery beyond this fails the server
description_max_chars = 500   # sanitization cap (§6.2)
schema_max_bytes = 16384      # per-tool inputSchema cap
```

---

## 5. Database Schema (migration 0004)

```sql
CREATE TABLE mcp_servers (
  server_id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,        -- ^[a-z0-9][a-z0-9_-]{0,31}$
  transport TEXT NOT NULL CHECK (transport IN ('http','stdio')),
  url TEXT,                         -- http: exact https URL
  command TEXT,                     -- stdio: absolute path
  args TEXT NOT NULL DEFAULT '[]',  -- JSON array
  env TEXT NOT NULL DEFAULT '{}',   -- JSON object; non-secret values only
  credential_ref TEXT,              -- credential store id; NEVER a value
  purpose TEXT NOT NULL,            -- operator-recorded ratification note
  enabled INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE mcp_tool_policies (
  server_id TEXT NOT NULL REFERENCES mcp_servers(server_id),
  tool_name TEXT NOT NULL,
  confirmation_policy TEXT,         -- NULL = default ("always")
  receipt_class TEXT,               -- NULL = default ("transactional")
  verify_tool TEXT,                 -- verifiable only: server tool name
  verify_key_param TEXT,            -- verifiable only: idempotency param
  timeout_s REAL,
  output_limit_bytes INTEGER,
  data_categories TEXT,             -- JSON array; NULL = default
  acked_snapshot_sha256 TEXT,       -- drift ack (§6.6)
  PRIMARY KEY (server_id, tool_name)
);

CREATE TABLE mcp_tool_snapshots (
  server_id TEXT NOT NULL REFERENCES mcp_servers(server_id),
  tool_name TEXT NOT NULL,
  snapshot_sha256 TEXT NOT NULL,    -- canonicalized name+desc+schema
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  PRIMARY KEY (server_id, tool_name)
);
```

New event types: `mcp_server_added`, `mcp_server_removed`,
`mcp_server_enabled`, `mcp_server_disabled`, `mcp_server_connected`,
`mcp_server_connect_failed`, `mcp_server_process_started`,
`mcp_server_process_exited`, `mcp_tools_registered`,
`mcp_tools_unregistered`, `mcp_tools_changed`, `mcp_drift_detected`,
`mcp_policy_set`, `mcp_policy_reverted`, `mcp_unsupported_server_request`.
Payloads carry names, hashes, and counts — never schemas, descriptions,
env values, or outputs.

## 5.1 Transaction Contracts (MUST)

- **Server mutation:** the row change and its audit event commit in ONE
  transaction. A server removal additionally marks that server's
  in-flight actions failed (`mcp_server_removed`) in the same
  transaction; the manager kills the process / closes the session and
  unregisters the tools after commit. No side effect between the two is
  possible because execution re-checks registration (§6.3).
- **Discovery swap:** for one server, snapshot upsert, policy-revert
  rows (§6.6), and the registry's unregister-then-register swap are
  atomic with the `mcp_tools_changed`/`mcp_tools_registered` event —
  the registry never exposes a half-updated server.
- **External dispatch (unchanged):** Phase 4's dispatch transaction —
  the `external_calls` disclosure row before any I/O — applies to every
  MCP call, both transports (a stdio call records host `local-process`).

The ten prior contracts remain inviolable.

---

## 6. Behavioral Contracts

### 6.1 Management surface (operator-only)

`/mcp/servers` routes on the local API and the `python -m
harness.cli.mcp` CLI (add/remove/enable/disable/list/policy/ack/test).
This surface is the ONLY writer of `mcp_servers` and
`mcp_tool_policies`. It is never reachable from model context: no tool
maps to it, no capability-catalog entry describes it, and its routes
reject any request bearing the internal tool-execution context. Every
mutation emits its audit event per §5.1. `credential_ref` names an
entry in the existing credential store; the surface accepts refs only —
a request containing a credential value is rejected outright (the
secrets detector runs on management inputs too).

### 6.2 Discovery and dynamic registration

On enable/connect and on `tools/list_changed`, the manager lists tools
and registers each as a `ToolSpec` with `tool_id =
"mcp.<server>.<tool>"`. The `mcp.` namespace is reserved: builtin and
ratified ids can never be shadowed by construction, and a discovered
tool whose name fails `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$` fails the
server's discovery (not silently skipped).

Defaults — deny-biased, relaxable only per-tool by the operator:
`side_effect_level = "external"`, `confirmation_policy = "always"`,
`receipt_class = "transactional"`, `data_categories = ["tool
arguments"]`, config-default timeout and output cap. MCP annotations
(`readOnlyHint`, `destructiveHint`, etc.) are third-party claims: they
are shown to the operator in the CLI and MUST NEVER relax a policy
automatically.

Sanitization before anything reaches the registry or model context:
descriptions are stripped of C0 controls (except newline/tab), capped
at `description_max_chars`, and prefixed `[mcp:<server>]` as a
provenance marker; `inputSchema` is size-capped, reduced to the
registry validator's supported subset (unsupported constructs degrade
toward server-side validation — the server revalidates anyway), and
never merged with any first-party schema. Server text is untrusted
content end to end and rides the existing untrusted observation
envelope when returned.

### 6.3 Execution through the gateway

MCP handlers are pure builders returning `McpRequest(server, tool,
arguments)`; the gateway remains the sole executor. At execute time the
gateway re-checks that the tool is still registered and its server row
is still enabled — a removal between dispatch and execute fails closed
with `mcp_server_removed`. Confirmation binding, disclosure content
(server name, exact host or `local-process`, data categories from the
policy row), credential fetch by the server's `credential_ref`,
post-response credential redaction, secrets scan, per-result redaction,
and output caps apply exactly as for Phase 4 tools. JSON-RPC transport
errors map to `mcp_error`; a result with `isError: true` maps to
`mcp_tool_error`; both follow the `provider_http_error` failure shape.
Result content: `structuredContent` preferred, else concatenated text
blocks; non-text blocks are dropped with an `omitted_content` count.
Server-initiated requests (sampling, elicitation, roots) are refused —
the client advertises no capabilities — and fail the call with
`mcp_unsupported_server_request`.

### 6.4 Transports

**HTTP:** exact `https` URL; every request passes the egress executor's
checks (TLS, no redirects, SSRF resolution guard) against the MCP host
partition. Local servers are reached via their Tailscale-served HTTPS
names, exactly like the reminder provider; the private/loopback denial
is not weakened.

**stdio:** the manager spawns `command` + `args` directly (argv exec —
no shell, ever), with an environment built only from the stored `env`
object plus the credential value for `credential_ref` if the server
needs one (injected by the manager at spawn, never stored, never
logged); the parent environment is NOT inherited. Working directory is
a per-server state directory. stderr is captured size-capped for the
operator log and scanned by the secrets detector before persistence.
Process-group kill on disable/remove/shutdown; crash → capped-backoff
restart with `mcp_server_process_exited` recording the exit status.
A stdio server runs as the harness's OS user without further sandboxing
in v1 — that containment gap is a recorded `RISKS.md` row, and vetting
the binary is explicitly the operator's ratification burden (§0.2).

### 6.5 Receipt classes and recovery

Default class is `transactional`, with one Phase 4 §0.1-item-4-style
routing rule this spec adds: a pending external MCP action found at
recovery, or failed ambiguously in flight, MUST route to the user
(`external_ambiguity_routed`) and MUST NOT auto-retry — an external
call with no verify path can never prove "did not happen", so it
inherits fire-and-forget crash semantics even under the transactional
label. `verifiable` is available only as an operator policy override
naming a `verify_tool` on the same server that looks the action up by
idempotency key (`verify_key_param` carries it); reconciliation before
any retry, exactly as `create_reminder`. `fire_and_forget` MCP
registrations are forbidden (§9).

**Deferred — ID-based verification (documented, not built).** Verifying
by a server-returned id (for servers without idempotency-key lookup)
requires: persisting the id out of the call result into the action
receipt at completion, a verify binding addressed by receipt path
(e.g. `latest.output.body.id`), and reconciliation-by-id in the
recovery router. That touches the receipt schema and `agent/recover.py`
routing and is deliberately out of v1. Activation: a `DECISIONS.md`
entry naming the first server that needs it, plus an amendment to this
section — not a new phase.

**Amendment (2026-07-28), receipt schema only.** Under the activation
clause above, and recorded in `DECISIONS.md` ("Reconciliation evidence
is a sibling of the tool payload, not a wrapper around it"), the durable
receipt envelope gains a sixth top-level key, `reconciliation`, carrying
the verify handler's observation. It is `null` on every receipt that had
no reconciliation, and it replaces the `output` rewrap that previously
nested the tool's own payload under `output.result`. `output` now holds
what the tool itself returned regardless of its `confirmation_policy`,
so an evidence path stops depending on tool policy.

ID-based verification itself remains **deferred and not built**. This
amendment satisfies the first of its three prerequisites — the call
result is now retained in the receipt at completion — on the path where
verification runs in the same iteration as the call. It supplies neither
the verify binding addressed by receipt path nor reconciliation-by-id in
the recovery router, and an action parked for later verification still
completes with no payload of its own, because §5.1 of
`BUILD_SPEC_PHASE4.md` writes a receipt only together with reconciliation
evidence. Building ID-based verification still requires its own
`DECISIONS.md` entry naming the first server that needs it.

### 6.6 Drift

Every discovery canonicalizes and hashes each tool's name +
description + schema into `mcp_tool_snapshots`. A changed hash emits
`mcp_drift_detected` and, for any tool whose policy was relaxed below
the defaults, atomically reverts that policy to defaults
(`mcp_policy_reverted`) until the operator re-acknowledges the new
snapshot (`mcp policy ack`, storing `acked_snapshot_sha256`). A server
changing what a tool claims to be forfeits the trust the operator
extended to the old claim; hash comparison cannot see behavioral drift
behind an unchanged schema — that residual is a `RISKS.md` row.

---

## 7. Relation to the Phase 4 Part II Ledger

Untouched. This spec activates no §7 item; the ledger, its §7.1
protocol, and its stop-line bullet remain exactly as written. If MCP
operation ever produces evidence for a ledger item (e.g. OTel's
three-incident trigger), that item still goes through §7.1.

---

## 8. Milestones and Acceptance Criteria

### M17 — Governance (this document set; no code)
Build: this file; `DECISIONS.md` entries (stop-line rewrite, `mcp`
dependency amendment, receipt-class rule); four `RISKS.md` rows;
`CLAUDE.md` authority-order, workflow, and hard-rules amendments;
`PROGRESS.md` paragraph.
Done when: all documents merged; `pytest -q` and `ruff check .` still
green; no source file changed.

### M18 — Client and manager
Build: `harness/mcp/client.py`, `harness/mcp/manager.py`, `[mcp]`
config, FakeMCP test doubles (in-process fakes for both transports).
Done when: offline tests cover handshake, discovery, `tools/call` with
plain-JSON and SSE-framed responses, `isError`, `tools/list_changed`,
reconnect, protocol-version mismatch failure, stdio spawn/kill with
no-shell and clean-environment assertions, capped stderr capture, and
refusal of server-initiated requests; the default suite makes no
network connection and spawns only the test's own fake; an import-scan
test proves `mcp` is imported only under `harness/mcp/`.

### M19 — Persistence and management surface
Build: migration 0004, `harness/store/mcp.py`, `/mcp/servers*` routes,
`harness/cli/mcp.py`.
Done when: CRUD round-trips through CLI→API→store; every mutation's
audit event commits in the mutation's transaction (crash-seam test);
a management request carrying a credential value is rejected and the
value appears in no sink; server removal kills the process group and
marks in-flight actions failed atomically; `enabled = false` master
switch makes routes return 409 and the manager connect nothing.

### M20 — Dynamic registry and gateway execution
Build: registry dynamic partition + `unregister` + reserved `mcp.`
namespace, `ToolSpec.credential_id`, `McpRequest` gateway branch,
sanitization at registration and context injection, policy defaults
and overrides, disclosure wiring.
Done when: a discovered tool executes end to end through
`gateway.execute` with confirmation binding, disclosure, secrets
scanning, credential redaction, and caps proven equivalent to the M13–
M16 semantics; a server named to collide with a builtin id cannot
shadow it; removal mid-flight fails closed; a `verifiable`-override
tool reconciles by idempotency key before any retry; a `transactional`
MCP action interrupted at every crash seam routes to the user and
never auto-retries; hostile descriptions and schemas arrive sanitized,
capped, and provenance-prefixed in the model context.

### M21 — Hardening, scenario suite, posture report
Build: poisoning and abuse scenarios (hostile server text attempting
host/command/policy injection, oversized streams, discovery floods,
drift-revert races), `PHASE5_GATES.md` generator in `harness.eval`,
README server-management documentation; optional `-m live` smoke
against one reference server over tailnet HTTPS.
Done when: scenarios pass offline; the report records 0 unauthorized
calls, 100% confirmation enforcement on gated MCP actions, 0
credential leaks, 0 shadowing registrations, drift handling exercised;
every `RISKS.md` Phase 5 row reviewed with outcome recorded; shipped
config dormant.

Definition of done for Phase 5: M17–M21 green alongside the entire
prior suite, `ruff check` clean, exactly one new dependency, and
`PHASE5_GATES.md` established as an ongoing posture record.

---

## 9. Stop Lines — MUST NOT Build

- Model-initiated server management, discovery, or policy change of any
  kind; no tool, prompt, memory, or context content can add, enable,
  name, or configure a server, host, command, or policy.
- Automatic policy relaxation from server-provided annotations,
  descriptions, or any other server-supplied content.
- Shell interpretation of stdio commands; relative command paths;
  parent-environment inheritance; credential values stored in
  `mcp_servers.env` or anywhere outside the credential store.
- MCP registrations outside the `mcp.` namespace, or any mechanism by
  which a discovered tool overrides a builtin or ratified tool.
- `fire_and_forget` MCP registrations.
- Wildcard or pattern entries in the MCP host partition.
- Server→client capabilities (sampling, elicitation, roots) — refused
  in v1; supporting any of them is a future amendment to §6.3, not an
  interpretation of it.
- Attaching servers whose purpose is payment, financial, or
  account-creation actions — those remain forbidden regardless of
  transport or confirmation.
- Autonomous MCP calls outside a task action: connections and
  discovery are lifecycle operations; `tools/call` happens only inside
  a dispatched, disclosed task action.

If any of these seems necessary to pass a test, the test is being
misread — re-read the milestone before writing code.
