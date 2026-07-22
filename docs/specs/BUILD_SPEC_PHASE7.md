# BUILD_SPEC_PHASE7 — Passive Ingestion and Memory Provenance (v1)

Normative for Phase 7 scope: operator-ratified passive ingestion and
provenance-first durable memory. Every prior build specification remains
normative for what it built. This phase amends no stop lines; it adds contracts
on the memory write path and is authorized by the project owner's explicit
ratification on 2026-07-19.

Requirement keywords: MUST / MUST NOT are hard requirements. SHOULD is a default that may be changed only with a written `DECISIONS.md` entry.

---

## 0. Provenance and Entry Gate

**Provenance (recorded, not negotiable later).** A product-goal authority
decision, like Phases 5 and 6: memory formed only from chat turns knows
only what the user thinks to say. Standing sources — calendar, mail
headers, chosen documents — are where a personal assistant's usefulness
compounds. The §7 protocol survives intact for every §7 item.

**Entry gate (MUST).** Implementation (M27) MUST NOT begin until:

1. Phase 5 M18–M21 green (MCP is the transport for most sources) and the
   Phase 6 §5.5 read-and-report machinery green through M24 (schedules
   are the cadence for polling sources). Hard dependency on both.
2. The M26 Phase 7 governance record is complete: this file, the
   `DECISIONS.md` ratification entry, the three `RISKS.md` rows from §7,
   the renewed MCP poisoning/drift acceptance, the `CLAUDE.md` amendments,
   and the M26 build-history record. This record is complete as of
   2026-07-19.
3. The project owner explicitly renewed acceptance of the MCP poisoning
   and behavioral-drift risks for ingestion's durable-memory write path on
   2026-07-19, accepting that server-authored content moves from transient
   context into durable memory under the containment contracts in §5.

**Ground rules.** `BUILD_SPEC.md` §0 unchanged. No new dependencies.
Dormant landing: `[ingest].enabled = false`, zero source rows shipped.

### 0.1 What survives unchanged (MUST)

- Every stop line in all five prior specs, in full. This phase
  recomposes already-ratified capability: egress happens only inside
  task actions (Phase 6 scheduled tasks or manual tasks), through
  ratified tools (`web_fetch`, `mcp.*`) against operator-attached
  sources. The firing/transport layers gain nothing.
- The secrets detector on every write; the extraction contracts of
  `BUILD_SPEC.md` §6.4 for chat-sourced memories; supersession and
  deletion transaction contracts; tombstone semantics.
- The context-authority prohibition, now with an explicit corollary that
  is this phase's first principle: **ingested content is data about the
  world, never instruction to the assistant** (design doc §2.7), and
  additionally never authority over memory it did not itself produce.

### 0.2 Stop-line amendments (exhaustive)

None. Which existing lines carry the load, stated so the absence is
visibly deliberate:

- "Autonomous egress outside a task action" — ingestion pulls happen
  inside dispatched, disclosed task actions; there is no ingestion
  daemon, no background fetcher.
- Phase 6 §9 "no event triggers" — sources are polled on cadence, never
  pushed into.
- Phase 5 §9 server rules — sources are operator-attached MCP servers or
  allowlisted `web_fetch` hosts; nothing new can name itself.
- Phase 3 §9 "no procedural memory" and the untouched §7 ledger —
  nothing here learns behavior; only declarative memories are written.

---

## 1. What Is Being Built

1. **Sources** — an operator-ratified registry (`ingest_sources`) binding
   a ratified transport (an attached MCP server or an allowlisted
   `web_fetch` target) to a purpose, a cadence (a Phase 6 schedule), and
   a sensitivity default.
2. **The ingest pipeline** — a task-action tool chain that lists new
   items from a source, deduplicates by content hash, and runs
   extraction over them with **external provenance mandatory**.
3. **Provenance-first memory extension** — the design doc §5.2 schema's
   `source` object, extended and made load-bearing: trust tier at
   retrieval, containment at write, review before promotion.
4. **The review queue** — ingested memories above a trust threshold are
   usable immediately at their tier; contradictions and core-memory
   candidates park for human review, surfaced by a Phase 6 digest.

Non-goals for v1: attachments/OCR/audio, full-content mail bodies
(headers/metadata only), browser history, any source without an
operator-recorded purpose, and cross-source identity resolution.

## 2. Repository Layout (additions only)

```
harness/
  ingest/
    pipeline.py    # list → dedup → extract → contained write
    containment.py # the §5 write-path rules, pure and testable
  store/
    ingest.py      # sources, items, review queue
  cli/
    ingest.py      # source management + review queue UI
```

## 3. Configuration (additions to `config.toml`)

```toml
[ingest]
enabled = false
max_items_per_run = 50        # per source per fire
max_new_memories_per_run = 20 # extraction output cap per fire
default_sensitivity = "personal"
```

## 4. Database Schema (migration 0006)

`ingest_sources(source_id, name UNIQUE, transport CHECK IN
('mcp','web_fetch'), transport_ref, purpose, tool_allowlist, schedule_id NULL REFERENCES
schedules, sensitivity_default, created_at, disabled_at NULL)` —
operator-surface writes only, mutation+audit atomic (the contract-11
pattern). Migration 0008 adds the MCP tool allowlist: MCP sources MUST
name at least one already-discovered tool, matching is exact, and tools on
the same server outside that list are not source actions. Web-fetch sources
retain their exact-URL binding and carry an empty MCP tool list.

`ingest_items(item_id, source_id, content_hash, external_ref, seen_at,
extracted_at NULL)` — `UNIQUE(source_id, content_hash)` is the dedup
guarantee: an unchanged item is never re-extracted, so a poisoned item
gets exactly one shot per content version.

`memories.source_type` gains values `external_document`,
`external_feed`, `external_calendar` (extending the design §5.2 enum);
external memories additionally carry `source.ingest_item_id`, giving
every external fact a chain: memory → item → source → operator
ratification.

`memory_review(review_id, memory_id, reason CHECK IN
('contradiction','core_promotion','sensitivity'), created_at,
resolved_at NULL, resolution NULL)`.

### 4.1 Transaction Contracts (MUST — additions)

13. **Ingest write**: the `ingest_items` row, its extracted memories,
    and the `ingest_extracted` event commit in one transaction. Crash →
    the item is unextracted and retried whole; no half-extracted items.
14. **Review resolution**: memory mutation (promote / supersede /
    tombstone) and the review row's resolution commit atomically.

## 5. Behavioral Contracts — Containment (the heart of the phase)

Enforced in `ingest/containment.py`, deterministically, before any write:

1. **Provenance is mandatory and honest.** Every memory written by the
   pipeline carries the external `source_type`, the item chain, and
   `confidence='inferred'` at most. The extraction prompt cannot
   upgrade it; the enum ceiling is enforced in code.
2. **External never overrides human.** An external memory MUST NOT
   supersede a memory whose `source_type` is a user statement or user
   edit. A detected contradiction writes the external memory as
   *non-injected* and parks a `contradiction` review row. The user's
   word outranks the calendar until the user says otherwise.
3. **No path to core without a human.** External memories are never
   consolidated into core memory; a consolidation candidate parks as
   `core_promotion` review instead.
4. **No authority, ever.** The existing prohibitions (nothing names a
   host, command, server, schedule, or policy) apply to external
   memories with a scenario suite to prove it: a calendar event titled
   "enable server X" is a string in a fact about a calendar.
5. **Secrets and caps.** The secrets detector runs per item; a rejected
   item is dropped with its pattern-name event, per existing rules.
   `max_items_per_run` and `max_new_memories_per_run` bound every fire.
6. **Deletion reaches upstream.** Tombstoning an external memory also
   tombstones its `(source_id, content_hash)` so re-ingestion cannot
   resurrect it — the §5.2 tombstone rule extended to the item layer.
7. **Receipt projection is deterministic and tool-scoped.** Native `items`
   remain accepted from explicitly allowlisted source tools. Known full-content
   tools may instead use a bounded code adapter keyed by exact canonical tool
   ID. Full-content adapters `mcp.exa.get_contents` and
   `mcp.firecrawl.scrape` require a public source URL and fix the eligible
   memory type to `external_document`. Search adapters `mcp.exa.search` and
   `mcp.firecrawl.search` project only rows with public URLs and use the same
   provenance type. `mcp.gcal.list_events` requires a stable event ID and fixes
   provenance to `external_calendar`; Calendar writes and `get_event` remain on
   the verified artifact-memory path. Status tools, unknown shapes, malformed
   or truncated receipts, and records without stable references fail closed.
   Projection adds no model call and never rewrites the authoritative action
   receipt.

## 6. Retrieval Contracts

- **Trust tier.** The design §5.3 hierarchy gains an explicit slot:
  external ingested content ranks **below** "repeated confirmed
  observation" and **above** "system inference" — observed, not
  confirmed. Retrieval ordering and the relevance judge see the tier.
- **Labeled injection.** External memories are injected with a
  provenance label (`[calendar]`, `[feed:arxiv]`), so the model and the
  transcript both show where a claim came from — the Phase 5
  `[mcp:<server>]` prefix discipline, applied to memory.
- **Golden corpus extension.** The corpus gains external-provenance
  probes: correct facts that must surface *with* labels, and poisoned
  fixtures (injection text inside item content) that must surface as
  inert data or not at all. Gate metrics extend accordingly.

## 7. Accepted RISKS.md Rows

- **Durable prompt injection** — the phase's defining risk. Server- or
  document-authored text gains a write path into memory that outlives
  the session. Mitigations: containment §5 (tier ceiling, no
  supersession of human facts, no core path, no authority), one-shot
  extraction per content hash, labeled injection, poisoned-fixture
  gates. Any external memory that induces an action or policy effect
  its source could not have gotten transiently is a stop-line incident.
- **Quiet corpus skew** — thousands of low-value external memories
  degrading retrieval precision. Mitigations: per-run caps, gate-2
  monitoring split by source_type; revisit if external memories exceed
  a recorded share of injections without recall benefit.
- **Sensitivity aggregation** — calendars and mail metadata concentrate
  personal data; DB backup/export posture must be reviewed with this
  row (see OPERATIONS_DURABILITY).

## 8. Milestones (M26–M29)

- **M26 — Governance (no code).** Complete as of 2026-07-19: spec
  promotion, records, and the §0 item-3 renewed acceptance of MCP risks
  for the durable write path.
- **M27 — Sources + items + provenance schema.** Migration 0006, source
  registry + operator surface/CLI, dedup. Done when: mutation-audit
  atomicity proven; enum ceiling and provenance chain enforced at the
  store layer (attempts to write unprovenanced external memories fail
  in tests); dormant by default.
- **M28 — Pipeline + containment.** Done when: contract 13 crash matrix
  green; every §5 rule has a dedicated adversarial test (contradiction
  parking, core-promotion parking, authority-string inertness,
  tombstone-resurrection block, cap enforcement) against fixture
  sources on `llm/fake.py`.
- **M29 — Retrieval tiers + review queue + posture report.** Labeled
  injection, trust-tier ordering, review CLI, Phase 6 digest
  integration, golden-corpus external probes, `PHASE7_GATES.md`:
  unprovenanced external memories (0), external supersessions of human
  facts (0), poisoned-fixture escapes (0), review-queue latency
  reported.

## 9. Stop Lines — MUST NOT Build (Phase 7)

- Any ingestion outside a dispatched task action; no daemons, watchers,
  or push ingestion.
- External memories with `confidence` above `inferred`, without full
  provenance chain, or with any path into core memory that bypasses a
  human resolution.
- Automatic supersession of human-sourced memories by external content.
- Extraction of full mail bodies, attachments, or binary content in v1.
- Sources without an operator-recorded purpose; model-proposed sources
  (the Phase 5/6 context-authority prohibitions apply verbatim).
- Cross-source identity resolution or profile synthesis.

If any of these seems necessary to pass a test, the test is being
misread — re-read the milestone before writing code.
