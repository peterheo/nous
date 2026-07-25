# Design: Obsidian Vault Integration (`obsidian`)

**STATUS: PROPOSED — NOT RATIFIED. NO AUTHORITY.** Written 2026-07-24 at
the operator's request as documentation-first design. Nothing here may be
built until the operator ratifies it (a `DECISIONS.md` entry answering
§11; Stage B additionally requires the amendment decision §11 question 3
records). Where this document and any ratified spec conflict, the
ratified spec wins without exception.

This design proposes **two stages with separate ratification acts**:

- **Stage A** — attach a read-only vault bridge as an ordinary Phase 5
  MCP server: query-time access to notes inside dispatched, confirmed
  task actions. Zero spec amendments, zero stop-line changes, zero
  harness code changes.
- **Stage B** — register the vault as the first live Phase 7 ingest
  source and flip `[ingest].enabled` on. Zero stop-line changes; one
  candidate spec-text amendment (§5, stated once in §11 question 3); a
  MINOR release boundary by the versioning policy (first enablement of
  a dormant feature).

Stage A is worth ratifying on its own and produces the usage evidence
that decides whether Stage B is worth its ceremony.

## 1. Goal

Let the assistant read the operator's Obsidian vault — the densest
durable store of the operator's own notes and knowledge — from inside
dispatched task actions ("what did I write about X", "summarize my notes
on the visa process"), and, in Stage B, let Phase 7 extract durable
external-provenance memories from selected folders on a schedule.

Strategic context, recorded honestly: Phase 7 is built and green but
dormant with zero source rows, and the `BUILD_SPEC_PHASE8_DRAFT.md`
entry gate requires `[ingest].enabled` in production ≥ 28 days with
≥ 100 external-provenance memories before lifecycle work may begin. A
vault source is the lowest-risk candidate to generate that evidence:
local, no network egress at all, and predominantly operator-authored
content. This design must still justify Stage B on direct value, not on
gate-feeding — hence the staging.

## 2. Governing constraints (why almost no spec changes)

- Phase 5 governs Stage A completely: operator-only attach, stdio server
  with absolute command path recorded at attach, `mcp.` namespace,
  gateway confirmation/disclosure/secrets/caps, calls only inside
  dispatched task actions. All of it applies unmodified.
- Phase 7 governs Stage B: `ingest_sources` already accepts `mcp`
  transport; migration 0008's tool allowlist names the single ingest
  tool; ingestion fires only inside a dispatched task action on a
  Phase 6 schedule (the no-daemons stop line means no live vault
  watching — a periodic sweep of changed notes is the ratified shape,
  and the right one).
- Stop-line check: reading local markdown is not payment, financial, or
  account-creation; no §9 bullet in any phase forbids the server. The
  Phase 7 §9 non-goals (no attachments, no binary content) are honored
  by construction: the bridge serves `.md` files only.
- Containment does the right thing for self-authored notes without
  modification, and this is worth stating for the ratifier: notes land
  as external provenance with `confidence='inferred'` at most, ranked
  below the operator's direct statements. That is correct, not overly
  conservative — vault content is often stale, aspirational, or quoted
  from third parties, and a note contradicting something the operator
  told nous directly parks a `contradiction` review row rather than
  winning. The operator's word outranks the vault until the operator
  says otherwise.
- One tension, stated once for the ratifier: `BUILD_SPEC_PHASE7.md` §5.7
  enumerates receipt-projection code adapters exhaustively by canonical
  tool ID. The bridge below avoids needing one by emitting the native
  `items` receipt shape, which `harness/ingest/adapters.py` accepts from
  allowlisted source tools with no code change — but the native path
  leaves `source_type` to the extraction model (containment still caps
  it inside the external enum). Pinning `external_document` requires a
  one-entry adapter, which extends the §5.7 enumerated list — a
  recorded spec-text amendment. §11 question 3 puts the choice to the
  ratifier rather than smuggling it.

## 3. Vault topology (precondition, Stage A)

The vault must be readable from the harness container on peter-sys. Two
workable shapes; §11 question 1 picks one:

1. **Recommended: vault replica on peter-sys, read-only bind mount.**
   The vault syncs to peter-sys by whatever mechanism the operator
   already trusts (Syncthing, git, or Obsidian Sync to a local client);
   the compose file mounts it read-only (e.g. `/vault`). The bridge
   then has no network surface at all and nous availability does not
   depend on a laptop being awake. Read-only at the mount level makes
   "the bridge cannot write" an OS fact, not just a code fact.
2. **Rejected-by-default: Streamable HTTP MCP server on the MacBook
   over tailscale.** Adds a network hop, an availability dependency on
   the laptop, and a second machine to the trust surface, for no
   capability the replica lacks.

## 4. Proposal — narrow in-repo bridge

`servers/obsidian_bridge.py`: standalone, stdlib-only stdio MCP server
on the exact `gcal_bridge.py` skeleton — no new dependency, **no network
I/O of any kind**, no filesystem writes, 200 KB pre-gateway output cap,
baked into the image (deploying it is an image rebuild per the
environment notes).

Argv-recorded configuration (operator-entered at attach, immutable to
the model, per Phase 4 §6.4):

- `--vault-root /vault` — the only readable root; every path resolves
  strictly inside it (symlinks resolved, traversal rejected).
- `--folders Notes,Projects` — comma-separated folder allowlist. Tools
  cannot see outside it; **no tool takes a folder-widening argument**,
  so model text can never broaden scope. Daily-note and template
  folders stay out by default.
- `--max-note-bytes 65536` — per-note content cap; larger notes are
  truncated with an explicit marker.

Per-note exclusion, honored deterministically in the bridge: a note
whose YAML frontmatter contains `nous: exclude` is invisible to every
tool. This gives the operator a sensitivity control inside Obsidian
itself, ahead of any harness-side gate.

Tools (three; every schema `additionalProperties: false`; all reads,
`readOnlyHint: true` — operator display only, as always):

| Tool | Effect | Notes |
|---|---|---|
| `search_notes(query, max_results≤10)` | read | deterministic lexical search (path + content substring match); returns path, title, mtime, and a bounded snippet per hit — never full content |
| `get_note(path)` | read | one note's content, capped; the interactive workhorse |
| `list_changed_notes(since?, max_results≤20)` | read | Stage B's ingest tool; returns full content of notes modified since the RFC 3339 bound, oldest first, as the native items shape: `items[]` of `{external_ref: <vault-relative path>, content, seen_at: <file mtime>}` |

Frontmatter and note text pass through as inert data; the bridge parses
YAML only far enough to honor the exclusion key, and never interprets
note content otherwise. All output flows through the existing untrusted
observation envelope and secrets redaction.

## 5. Stage B — the ingest source

One `ingest_sources` row, created by the operator with a recorded
purpose ("durable extraction from actively maintained note folders"):
`transport='mcp'`, `transport_ref` the attached server, tool allowlist
exactly `["list_changed_notes"]`, a Phase 6 schedule (daily is plenty),
`sensitivity_default='personal'`.

How the existing machinery carries it, with no new behavior:

- **Dedup**: `UNIQUE(source_id, content_hash)` means an unchanged note
  is never re-extracted and an edited note (new hash) gets exactly one
  fresh extraction. Known limitation, recorded honestly: re-extracting
  an edited note can re-derive facts from its unchanged portions as
  near-duplicate memories. Memory-level dedup is Phase 8 lifecycle
  scope; until then the per-run caps bound the blast radius.
- **Caps**: `max_items_per_run = 50` and `max_new_memories_per_run = 20`
  apply per fire, unchanged.
- **Provenance**: every memory carries the chain memory → item →
  source → operator ratification, with `external_ref` the
  vault-relative path — so any memory is traceable to the exact note.
- **Deletion**: tombstoning an extracted memory tombstones its
  `(source_id, content_hash)`; re-ingestion cannot resurrect it. A note
  deleted from the vault stops producing items, but memories already
  extracted persist until superseded or tombstoned — lifecycle expiry
  is Phase 8, not this design.
- **Review**: contradictions with human-sourced memories and
  core-promotion candidates park for review and surface via the
  existing Phase 6 digest, unchanged.

Enabling the source is the versioning event: flipping
`[ingest].enabled = true` with a shipped source row is a MINOR release,
so Stage B ends with the full-suite ceremony and regeneration of every
phase-gate posture report, per `CLAUDE.md ## Versioning`.

## 6. Policies and confirmation

Registration defaults stand: `side_effect = external`,
`confirmation_policy = "always"`, `receipt_class = "transactional"`
(reads observe; nothing here is verifiable-class). `data_categories`:
"note paths, note text from allowlisted folders".

Consequence worth naming, exactly as the gcal design named it: a
Phase 6 scheduled ingest fire cannot run while `list_changed_notes`
requires interactive confirmation. Stage B is inert without a recorded
relaxation for that single tool. The case for relaxing it is the
strongest any tool has yet presented — read-only, local-process, zero
egress, folder-allowlisted, serving a source the operator ratified with
a purpose — but it is still a separate recorded operator decision, and
§11 question 4 makes it explicit. `search_notes` and `get_note` keep
confirmation-always in v1 regardless.

## 7. Security analysis

- **No credential exists.** The bridge takes no secret, calls no
  network, and `credential_ref` is empty. The entire §4-of-gcal class
  of risk is absent by construction.
- **Injection surface**: mostly operator-authored text, but not purely —
  web clippings, pasted emails, and templated content are third-party
  text inside notes. Containment is the existing stack (untrusted
  envelope, tier ceiling, no supersession of human facts, no core path,
  authority strings inert, one-shot extraction per content hash,
  labeled `[note:<path>]`-style injection); the poisoned-fixture gates
  extend to vault fixtures in Stage B. Standing channel, recorded as a
  RISKS row.
- **Sensitivity aggregation**: the vault concentrates personal material
  beyond what calendar metadata does. Mitigations: folder allowlist at
  argv, `nous: exclude` per note, `sensitivity_default='personal'`,
  per-item secrets detector, and the existing RISKS row's requirement
  that backup/export posture be reviewed alongside
  (`OPERATIONS_DURABILITY`). The LoRA live-harvest pipeline is
  unaffected in mechanism — vault text surfacing in sessions passes the
  same redaction-and-abstraction gates as any observation — but vault
  attachment raises the stakes on the sensitive-tier exclusion, noted
  for that ledger.
- **Corpus skew**: a large vault could flood retrieval with low-value
  `inferred` memories. Mitigations: folder scoping, per-run caps, and
  the existing gate-2 monitoring split by `source_type`; the accepted
  RISKS row's revisit trigger applies unchanged.
- **Scope-widening**: vault root and folder allowlist are argv facts;
  path traversal and symlink escape are rejected in the bridge and
  tested; the read-only mount makes writes impossible below the code.
- **Availability/tamper**: whatever syncs the vault to peter-sys can
  write to it; that mechanism is inside the trust boundary and is the
  operator's §6.4-style vetting burden, recorded at ratification.

## 8. Alternatives rejected

- **Obsidian Local REST API plugin + community MCP server**: requires
  the Obsidian app running headed, a plugin trust decision, an HTTP
  listener, and a Node runtime — four surfaces a ~300-line stdlib
  bridge over a read-only mount does not have. The vault is just
  markdown; the app adds nothing for reading.
- **Community filesystem MCP servers**: generic write-capable surfaces
  and un-audited binaries; §6.4 makes vetting them the operator's
  burden. The in-repo bridge is the cheaper ratification, as with gcal.
- **First-party ratified tool** à la `create_reminder`: re-opens the
  Phase 4 §6.5 closed list; Phase 5 exists precisely so this is not
  needed.
- **Write-back (nous → vault)**: two writers on synced files, per-write
  confirmations, and digest delivery is Phase 11 draft scope. Excluded
  from v1 entirely; the read-only mount enforces it.
- **Skipping Stage A**: attaching and immediately ingesting would spend
  the MINOR-release ceremony before any evidence that vault content
  earns durable memory. Staging is the point.

## 9. Acceptance tests and ceremonies

Offline first, `tests/servers/test_obsidian_bridge.py` in the existing
bridge-test pattern: argv validation (root exists, folder list
non-empty); path traversal and symlink-escape rejection; folder
allowlist enforcement across all three tools; `nous: exclude`
invisibility; per-note and total output caps with truncation markers;
`since` bound and `max_results` enforcement; native items shape
(`external_ref`/`content`/`seen_at`) exactness; `.md`-only filtering;
no writes, no network, no redirects anywhere in the module.

Stage A ceremony, evidence in
`build_history/phase5/verification/LIVE_OBSIDIAN_ATTACH.md`: read-only
mount verified from inside the container (a write attempt fails), add
with recorded purpose and empty `credential_ref`, discovery returns
exactly three tools sanitized, then a confirmed live `search_notes` +
`get_note` inside a task, including one note carrying `nous: exclude`
proven invisible. New RISKS rows: note-content injection channel,
vault sensitivity aggregation, sync-mechanism trust.

Stage B ceremony, evidence under `build_history/phase7/verification/`:
source row created with purpose; scheduled fire observed end-to-end;
provenance chain spot-checked memory → item → note path; poisoned
vault fixture (injection text in a note) inert in the golden corpus;
edited-note re-extraction and tombstone-resurrection block verified
live; then the MINOR release: version bump, full `pytest -q`,
`ruff check .`, `ruff format --check .`, and green regeneration of all
posture reports.

## 10. What this deliberately does not touch

No stop-line amendment in either stage. No write path to the vault by
any mechanism. No daemons or watchers — ingestion remains
schedule-fired task actions only. No change to `web_search`,
`web_fetch`, `create_reminder`, gcal, or any existing policy. No
attachments, no binary content, no non-markdown files. No cross-source
identity resolution. `[egress].allowed_hosts` untouched (stdio dispatch
records `local-process`; this bridge has no origins at all). Phase 8
lifecycle machinery is not built early no matter how much near-duplicate
pressure the vault creates — that pressure is Phase 8 entry-gate
evidence, nothing more.

## 11. Questions for the ratifier

1. **Topology**: vault replica on peter-sys with read-only bind mount
   (recommended, §3), or remote MCP over tailscale? If the replica:
   which sync mechanism, recorded as the trust-boundary fact §7 names?
2. **Folder allowlist**: which folders constitute v1 scope? (Recommend
   starting with one or two actively maintained folders, not the vault
   root.)
3. **Source-type pinning** (Stage B): accept the native-items path with
   model-chosen external `source_type` (zero spec change; containment
   still bounds the enum), or add a one-entry §5.7 adapter pinning
   `external_document` (recommended — honest provenance beats zero
   diff), which requires a recorded `BUILD_SPEC_PHASE7.md` §5.7
   amendment naming `mcp.obsidian.list_changed_notes`?
4. **Confirmation relaxation** (Stage B): relax `list_changed_notes` to
   run unconfirmed inside scheduled ingest fires (recommended, §6 —
   without it Stage B is inert), while `search_notes` and `get_note`
   keep confirmation-always?
5. **Stage B trigger**: ratify Stage B now contingent on Stage A
   evidence, or hold Stage B unratified until a recorded review of
   Stage A usage (recommended — the gcal pattern of deliberately
   unclaimed verification, applied at stage granularity)?
