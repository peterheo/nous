---
name: extend-nous
description: How to add a component to the Nous harness without breaking the boundaries that already hold — a database migration, a tool (builtin, external, or MCP-backed), a background job kind, or a config section. Covers where each one registers, what the runtime validates and rejects, and the four questions to answer before enabling any new capability. Load when adding, registering, or wiring any of these: "add a migration", "new tool", "new job kind", "add a config switch", "why won't my tool register", "migrations must not contain pragmas", "the worker isn't picking up my job".
---

# Extending the harness

Every one of these lands through a registration point that validates it. Add
the thing, register it, and let the existing check reject a bad shape — do not
add a branch to work around one.

## Add a migration

New file `harness/store/migrations/00NN_name.sql`, next number in sequence.
**Read the directory rather than trusting this line** — it has been stale
before, and a spec written against a stale tail names a migration number that
is already taken (`0023_code_projects.sql` is the tail as of 2026-08-16).
The runner in `harness/store/db.py`
globs the directory in sorted order, applies each file in one transaction, and
records the version in `schema_migrations`.

Two rules the runner enforces itself:

- **No pragmas inside a migration file.** `db.py:62` rejects any statement
  starting with `PRAGMA`. Connection pragmas (`foreign_keys`, `journal_mode`)
  are set by the runner, not by migration text.
- **Idempotent by version.** A version already in `schema_migrations` is
  skipped, so editing a shipped migration changes nothing on an existing
  database and silently diverges it from a fresh one. Never edit a shipped
  migration; add the next number.

Migration, rollback, and idempotence tests run end to end in `tests/store/` —
the session schema template in `tests/conftest.py` falls through to the real
runner whenever a test stages its own migrations.

## Add a tool

Declare a `ToolSpec` (`harness/tools/registry.py:46`) in:

- `harness/tools/builtin.py` — local, read-only
- `harness/tools/external.py` — ratified external ones
- MCP-backed tools come through `harness/mcp/manager.py`, not a hand-written spec

Register in `build_registry` / `register_external_tools`, both wired from
`harness/api/services.py:build_services`.

**Read `register`'s rejection list in `registry.py` before writing the spec** —
it is the real specification and it is stricter than it looks.
`ToolRegistrationError` fires on: a reserved `mcp.` namespace, a duplicate
`tool_id`, an invalid `receipt_class`, invalid limits, an invalid
`side_effect_level` or `confirmation_policy`, a missing or non-allowlisted host
disclosure, disclosure on a non-external tool, a `verifiable` tool with no
`verify` handler, a `fire_and_forget` MCP tool (forbidden outright) or one
without `always` confirmation, a duplicate generated argument, an invalid
`memory_distillation` value, a parallel MCP tool, and an unsafe
`parallel_safe` combination.

Two of those deserve naming because they are easy to get wrong:

- `receipt_class` is `transactional` / `verifiable` / `fire_and_forget`, and a
  `verifiable` tool may not sit at `external` side-effect level.
- `parallel_safe` is an explicit capability grant. It is never inferred from a
  read-only-looking schema or an MCP annotation; the graph admits only tools
  carrying the flag.

`memory_distillation` is the artifact-memory allowlist — it must agree with the
tool-name tag in `harness/mcp/manager.py`, and widening the eligible set needs
a `DECISIONS.md` entry first.

## Add a job kind

A coroutine over `JobDeps` (`harness/jobs/handlers.py:31` — database, llm,
registry, artifact-memory settings, lifecycle settings, embedding dimension),
added to the `HANDLERS` mapping. `HANDLED_KINDS` derives from `HANDLERS`, so the
worker claims exactly what it can dispatch.

Do not branch in the worker loop. If a kind needs something not on `JobDeps`,
add the field to `JobDeps` — it is built per iteration from the worker's own
attributes so a test that replaces something on the worker still reaches the
handler.

## Add a config section

A `[section]` in `config.toml` plus a validated dataclass in `harness/config.py`
subclassing `_Config` (see `ArtifactMemorySettings` at `config.py:240` for the
pattern — `Field(default=…, ge=…, le=…)` for bounded numbers, tuples for lists).
Thread it through `build_services`.

A new capability's switch defaults to **off**. A staged rollout gets a shadow
flag that records events without writing durable state, the way
`answer_distillation_shadow` does.

## Before enabling any new feature

Answer four questions — precise answers usually make the required development
and testing scope self-evident:

1. What new thing can the system now do?
2. What must never happen because of it?
3. Which tests prove those boundaries?
4. How will the system recover when it fails halfway through?

Write the acceptance tests before the code. If the capability touches a
phase's scope, load the `phase-posture` skill and that spec's §9 first.
