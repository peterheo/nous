# CLAUDE.md — Local Assistant Harness

## What this project is
A local-first personal assistant with durable memory. Single user, single
SQLite database, one llama.cpp-served model. Phases 1–4 Part I are built and
verified (M1–M16), including the bounded agent loop, reversible local writes,
and deny-by-default external actions. Phase 4 Part II remains governed by
`BUILD_SPEC_PHASE4.md` §7 and MUST NOT be implemented without its metric
trigger, attribution test, and recorded spec amendment. Phase 5 (general MCP
client) is built and posture-verified (M17–M21, 2026-07-18);
`BUILD_SPEC_PHASE5.md` governs it, including the four stop-line amendments its
§0.2 names exhaustively. Phase 6 (scheduled task origination) is built and
posture-verified (M22–M25, 2026-07-18);
`BUILD_SPEC_PHASE6.md` governs it, including the single
stop-line amendment its §0.2 names exhaustively; its M23 entry gate requires
Phase 5 fully built first. Phase 7 (passive ingestion and memory provenance)
was ratified, built, and posture-verified (M26–M29, 2026-07-19);
`BUILD_SPEC_PHASE7.md` governs it with zero stop-line amendments and
`PHASE7_GATES.md` records its green posture. Ingestion is **live, not
dormant**: `[ingest].enabled = true` since 2026-07-22 (commit `8587c39`), with
two operator-registered MCP sources (`exa-documents`, `calendar-events`), each
scoped by an exact per-tool allowlist (DECISIONS.md 2026-07-22). Phase 8
(memory lifecycle) was
ratified 2026-07-24 by operator waiver of its unmet entry-gate evidence
(DECISIONS.md entry of that date), then built and posture-verified
(M30–M33, 2026-07-24, `docs/gates/PHASE8_GATES.md`);
`BUILD_SPEC_PHASE8.md` governs it with zero
stop-line amendments, every numeric threshold is a provisional placeholder,
the feature lands dormant (`[lifecycle].enabled = false`), and the waived
evidence must be re-measured before that switch may ever flip true. Phases
9–12 (standing grants, long-horizon goals, assistant-originated
communication, reflective governance) were ratified 2026-07-24 as normative
specs by operator direction (DECISIONS.md entry of that date). Phase 9 was
then entered 2026-07-25 with a **partial** gate disposition: M34–M35 are
built (corrections capture and the trust ledger — evidence only, zero gateway
change), while **M36–M37 remain gated** because §0 item 2 measured 0 of 30
unattended scheduled fires and the corrections re-arm needs 14 days; Phase 9
stays dormant (`[grants].enabled = false`) and its two §0.2 amendments stay
inoperative. Phases 10–12 carry document authority only, unbuilt and
entry-gate closed: no code until each §0 gate passes (or a recorded waiver),
every numeric threshold is a provisional placeholder pending each phase's
entry-time re-ratification, and the Phase 10/11 stop-line amendments are text
until each spec's own machinery is built and ratified.
`DESIGN_PHASE7_INGESTION.md`
remains the superseded draft;
`OPERATIONS_DURABILITY.md` remains non-normative: Workstreams A and B
have been executed and verified, while Workstream C is unstarted.
`DESIGN_OBSERVATION_TOKEN_REDACTION.md` was ratified 2026-07-19
(DECISIONS.md entry naming its §4 amendments; §8 questions answered as
proposed): tool observations get in-place token redaction with a re-scan
backstop and a >10-redaction density cutoff. Implementation and the required
live sqlite.org/wal.html re-verification completed 2026-07-19.

**Artifact memory** is the one shipped feature that belongs to no phase. Built
2026-07-22 (commit `a616415`) from
`docs/plans/TOOL_AND_ANSWER_MEMORY_IMPLEMENTATION_PLAN.md` — Stages A and B
only, that plan's own §13 recommended first delivery — and recorded in
`build_history/phase5/verification/TOOL_ACTION_MEMORY_IMPLEMENTATION_2026-07-22.md`.
It is **live** (`[artifact_memory].enabled = true`): a successful Google
Calendar `create_event`/`get_event`/`update_event` action inside a dispatched
task enqueues a `distill_action` job in the same transaction as its
`action_completed` event, and the P2 worker deterministically projects six
receipt fields into an episodic `tool_observation` memory with
`memory_artifact_sources` provenance. There is no model call on that path, so
hostile calendar text is inert by construction. As of 2026-07-25 it has
produced exactly one artifact row in production. Note that the plan is a plan,
not a spec: it carries no normative or stop-line authority, and extending the
feature needs a DECISIONS.md entry.

**Stage D (verified answer claims)** was built 2026-07-25 by operator direction
(DECISIONS.md that date; record in
`build_history/plans/STAGE_D_IMPLEMENTATION_2026-07-25.md`). A completed task
enqueues `distill_answer`; the model proposes
`{subject_key, action_id, field_path, value}` under a schema with **no prose
field**, code verifies the value against the normalized receipt field, and the
memory value is rendered from that verified field — so no model-authored text
ever enters memory. Only numbers, booleans, and timestamps are citable, which
keeps attacker-controlled receipt strings structurally uncitable. It lands
**dormant** (`answer_distillation_enabled = false`) with
`answer_distillation_shadow = true`, and all its thresholds are provisional
placeholders. Enabling is two steps: switch on with shadow left true, review
the `answer_claim_shadow` events, then set shadow false. Do not shortcut that —
there is no non-injectable fallback, because the `memories` CHECK in
`0006_ingest.sql` requires `injection_allowed = 1` on every non-external row,
making a non-injectable `assistant_claim` schema-illegal. Plan Stages C and E
remain unbuilt.

## Repository layout
Authored documentation lives under `docs/` (reorganized 2026-07-20):
- `docs/specs/` — normative build specs; `docs/specs/drafts/` holds the
  unratified mobile draft (Phase 9–12 were ratified out of drafts 2026-07-24).
- `docs/design/` — rationale docs (`cognitive_agent_harness_design_v*`) and
  `DESIGN_*` notes.
- `docs/gates/` — generated phase-posture reports (`PHASE*_GATES.md`).
- `docs/operations/` — operations plans (`OPERATIONS_DURABILITY.md`).
- `docs/plans/` — implementation plans for non-phase work
  (`TOOL_AND_ANSWER_MEMORY_IMPLEMENTATION_PLAN.md`). Plans are not specs: they
  carry no MUST/MUST NOT authority and amend no stop line.
- `docs/project/` — living project records (`RISKS.md`, `DECISIONS.md`,
  `PROGRESS.md`).
- `docs/phase3/` — legacy Phase 3 records.

Root keeps `CLAUDE.md` and `README.md`; `build_history/` is unchanged. The
pending moves are complete as of 2026-07-25: `DECISIONS.md` and `PROGRESS.md`
live in `docs/project/`, `cognitive_agent_harness_design_v7.md` in
`docs/design/`. The legacy `src/` prototype (with `config.yaml` and `eval/`)
was deleted the same day by recorded operator decision; git history preserves
it, last touched in `3805a24`.

## Authority order
1. `docs/specs/BUILD_SPEC.md` — normative for Phases 1–2. MUST/MUST NOT are binding.
2. `docs/specs/BUILD_SPEC_PHASE3.md` — normative for Phase 3 work only; its entry
   gate governs whether any Phase 3 code may be written.
3. `docs/specs/BUILD_SPEC_PHASE4.md` — normative for Phase 4 work only; double-gated:
   its §0 entry gate governs Part I, and each Part II item additionally
   requires its §7 metric trigger recorded before any code.
4. `docs/specs/BUILD_SPEC_PHASE5.md` — normative for MCP scope only; where it and
   prior text differ on MCP scope, it wins, but only through the stop-line
   amendments named in its §0.2. Its §0 entry gate governs M18+.
5. `docs/specs/BUILD_SPEC_PHASE6.md` — normative for scheduled-origination scope only;
   where it and prior text differ on that scope, it wins, but only through
   the single stop-line amendment named in its §0.2. Its §0 entry gate
   governs M23+.
6. `docs/specs/BUILD_SPEC_PHASE7.md` — normative for passive-ingestion and external
   memory-provenance scope only; it amends no prior stop line. Its §0 entry
   gate governs M27+.
7. `docs/specs/BUILD_SPEC_PHASE8.md` — normative for memory-lifecycle scope
   only; it amends no prior stop line. Its §0 entry gate was waived by
   recorded operator decision (DECISIONS.md 2026-07-24); the waiver's binding
   re-validation duty attaches to any future `[lifecycle].enabled = true`.
8. `docs/specs/BUILD_SPEC_PHASE9.md` — normative for standing-grant scope
   only. Entered 2026-07-25 by operator direction with a **partial**
   disposition (DECISIONS.md that date): M34 done, M35 authorized by §0 item
   3's own re-arm clause, **M36 and M37 remain gated** on item 2 (measured at
   0 of 30 unattended fires) and on 14 days of M35 corrections data, no
   earlier than 2026-08-08. Its two §0.2 stop-line amendments stay
   inoperative until M36 ships — external mutations keep
   `confirmation_policy: "always"` and scheduled gated actions keep parking.
9. `docs/specs/BUILD_SPEC_PHASE10.md` — normative for long-horizon-goal scope
   only; same posture: ratified 2026-07-24, §0 entry gate closed and NOT
   waived (it additionally requires Phase 9 built and production-proven), one
   §0.2 amendment that is text-only until built per the spec.
10. `docs/specs/BUILD_SPEC_PHASE11.md` — normative for
    assistant-originated-communication scope only; same posture: ratified
    2026-07-24, §0 entry gate closed and NOT waived, one §0.2 amendment that
    is text-only until a message class is operator-ratified per the spec.
11. `docs/specs/BUILD_SPEC_PHASE12.md` — normative for reflective-governance
    scope only; same posture: ratified 2026-07-24, §0 entry gate closed and
    NOT waived; it amends zero stop lines by design.
12. `docs/design/cognitive_agent_harness_design_v7.md` — rationale and
   background only. Supersedes v6
   (`docs/design/cognitive_agent_harness_design_v6.md`), retained unchanged as
   the Phase 1–7 closeout snapshot; v5
   (`docs/design/cognitive_agent_harness_design_v5.md`) remains the predictive
   record.
13. This file — working conventions.

## Workflow
- Follow BUILD_SPEC milestones M1→M7 and BUILD_SPEC_PHASE3 milestones
  M8→M12 strictly in order; these are complete. A milestone is done only
  when its acceptance tests pass. Phase 4 Part I starts at M13 only after
  the BUILD_SPEC_PHASE4 §0 entry gate and revision checkpoint both pass;
  M13–M16 are now complete. Part II has no generally buildable milestone.
  Phase 5 proceeds M17→M21 strictly in order per BUILD_SPEC_PHASE5 and is
  complete. Phase 6 proceeds M22→M25 strictly in
  order per
  BUILD_SPEC_PHASE6; M22–M25 are complete. The M23 §0 entry
  gate was satisfied by Phase 5 M18–M21 and its green posture report.
- Phase 7 proceeds M26→M29 strictly in order per `BUILD_SPEC_PHASE7.md`.
  M26–M29 are complete. Phase 5 and Phase 6 dependency gates remain green and
  the renewed durable-ingestion risks stay accepted. The feature is **enabled
  and carrying real data** — `[ingest].enabled = true` since 2026-07-22 — so
  treat any change here as touching live behavior, not a dormant path.
  Measured 2026-07-25: 2 sources, 18 items all extracted with none tombstoned,
  and 41 external memories (21 `external_document`, 20 `external_calendar`).
  Widening a source's exact tool allowlist is an operator-recorded act.
- Phase 8 proceeds M30→M33 strictly in order per `BUILD_SPEC_PHASE8.md`.
  M30–M33 are complete and `PHASE8_GATES.md` records its green posture.
  Entry was by operator waiver (2026-07-24), so all Phase 8 thresholds are
  provisional placeholders and the feature lands dormant
  (`[lifecycle].enabled = false`); re-measuring the waived evidence and
  confirming every placeholder in `DECISIONS.md` is a hard precondition of
  enablement.
- Phase 9 proceeds M34→M37 strictly in order per `BUILD_SPEC_PHASE9.md`.
  M34–M35 are complete (2026-07-25). **M36 and M37 are gated and MUST NOT be
  built** until: §0 item 2 genuinely re-arms (scheduled origination enabled in
  production, ≥30 clean unattended fires, zero attributed incidents — measured
  at 0 on entry), ≥14 days of M35 corrections data exist (no earlier than
  2026-08-08), and the §6.1 shape-mismatch question recorded in `RISKS.md` is
  resolved in `DECISIONS.md` before M36 is written. Phase 9 stays dormant
  (`[grants].enabled = false`) with zero grant rows; its two §0.2 amendments
  are inoperative until M36 ships.
- Phases 10–12 are ratified but NOT started. Their milestone ranges are
  reserved: Phase 10 M38→M41, Phase 11 M42→M45, Phase 12 M46→M48, each
  strictly in order per its spec. No code for any of them may be written
  until that phase's §0 entry gate passes (or a recorded operator waiver) and
  its governance milestone (M38/M42/M46) performs the entry-time
  re-ratification against real evidence — those milestones were NOT
  discharged by the 2026-07-24 document ratification. Phase 10's gate
  additionally requires Phase 9 built, green, and production-proven, which
  the M36 gate above blocks.
- Before writing code for a milestone, write its acceptance tests first.
- Test scope by change type (recorded 2026-07-21, see `DECISIONS.md`):
  - For an ordinary feature change, bug fix, or refactor, run only the tests
    that exercise the affected behavior (the relevant module, contract family,
    and its regression tests), plus `ruff check .` on the touched files. You do
    not need the whole offline suite for iteration.
  - Run the full offline `pytest -q` (with `ruff check .` and
    `ruff format --check .`) only at release ceremonies: milestone acceptance,
    phase-gate regeneration, and version updates. These ceremonies are
    non-negotiable — a milestone is still "done" only when its full acceptance
    suite passes, and a phase gate still regenerates against the full suite.
  - "Relevant tests" must include any test a real production failure created
    for the code you touched; never skip a regression test that guards the path
    you are editing.
- After each milestone: run the full `pytest -q` and `ruff check .`, update
  `PROGRESS.md` (one paragraph), record any spec deviation in `DECISIONS.md`.
- Every phase/milestone implementation MUST leave a record under
  `build_history/phase<n>/` (`planning/`, `implementation/`,
  `verification/` as applicable — e.g.
  `build_history/phase4/implementation/M13_IMPLEMENTATION.md`): what was
  built, notable choices, and how it was verified. Live verifications get
  their own file under `verification/`. `PROGRESS.md` stays one paragraph;
  the detail lives here.
- At each phase gate, review every row in `docs/project/RISKS.md` alongside the Phase 4 §7 sophistication ledger.
- Commit per milestone with message `M<n>: <summary>`.

## Commands
- Test (relevant subset, day-to-day): `pytest -q path/to/test_file.py` or
  `pytest -q -k <expr>` — run the tests covering the change you made.
- Test (full offline suite): `pytest -q` (offline; never requires a running
  model). Required only at release ceremonies — milestone acceptance,
  phase-gate regeneration, and version updates (see `## Versioning`).
- Test-suite audit and consolidation proposal: `TEST_SUITE_MAINTENANCE.md`
  (`pytest -q` remains the full offline command; the 2026-07-21 workflow change
  narrowed *when* the full run is required, not what `pytest -q` collects)
- Live smoke (optional, needs servers): `pytest -q -m live`
- Lint: `ruff check .` and `ruff format .`
- Run: `uvicorn harness.api.app:app --port 8321`
- Chat REPL: `python -m harness.cli.chat` (`--partition personal|work` sets the
  session's Phase 8 partition context; operator surface only)
- Memory CLI: `python -m harness.cli.memory --help`
- Lifecycle CLI: `python -m harness.cli.lifecycle --help` (expiry report,
  stale queries and reversal, contradiction digests, partition reassignment)
- Grants CLI: `python -m harness.cli.grants --help` (eligibility ledger by
  (tool, argument shape); record a correction against a completed action).
  Read-and-record only — there is no grant subcommand, because grant creation
  is M36 and gated.
- Jobs CLI: `python -m harness.cli.jobs --help` (queue depth, `list --status
  dead`, `show <job_id>` with its failure events, `requeue <job_id>`).
  Store-only and operator-only: requeue has no HTTP surface by design.
- Deployment health: `sh deploy/check-nous.sh` (reads `/health` inside the
  container and alerts on an oversized `harness.db-wal`); `GET /health`
  reports worker liveness, crash count, and queue depth, and degrades when the
  worker is dead or stalled or dead jobs exist.
- Logs: stderr only, level from `NOUS_LOG_LEVEL` (default WARNING). The events
  table stays the durable audit record; logging covers the failures that can
  make it unavailable.
- Image dependencies: the Dockerfile installs `requirements.lock` (hash-pinned)
  and only then `pip install --no-deps -e .`. Regenerate the lock with
  `uv export --no-dev --no-emit-project -o requirements.lock` whenever
  `uv.lock` changes, and commit both together.

## Versioning
A **version update** is a bump to `version` in `pyproject.toml`, committed and
tagged `vX.Y.Z`. It marks a release boundary and is the trigger for a full
`pytest -q` + `ruff check .` + `ruff format --check .` run and green
regeneration of every phase-gate posture report before the tag lands. Nous
follows semantic versioning while it is pre-1.0:
- **PATCH** (`0.1.x`): bug fixes, refactors, doc/test-only changes, and
  internal cleanups with no change to external behavior or any durable
  contract. Most day-to-day commits are patch-level and do not bump the
  version on their own.
- **MINOR** (`0.x.0`): a new backward-compatible capability reaches "done" —
  completing a phase and its posture gate, shipping a new local or MCP tool,
  or enabling a previously dormant feature (as `[ingest].enabled` was on
  2026-07-22 and `[schedules].enabled` on 2026-07-25; the remaining dormant
  switches are `[lifecycle]` and `[grants]`). No breaking change to the SQLite
  schema, the HTTP API, or the three inviolable transaction contracts.
- **MAJOR** (`x.0.0`): a breaking change to a durable contract — a
  non-backward-compatible SQLite schema migration, any change to the three
  inviolable transaction contracts (turn commit, supersession, deletion), an
  incompatible HTTP API change, or a stop-line amendment that changes
  external-action posture.

Accumulate patch/minor-worthy work on a branch and cut the version bump when a
coherent release boundary is reached (typically a milestone acceptance or phase
gate); that bump is when the full offline suite must be green.

## Hard rules
- Dependency allowlist: fastapi uvicorn httpx pydantic sqlite-vec pytest
  pytest-asyncio ruff, plus `mcp` for Phase 5 only (DECISIONS 2026-07-18;
  importable only under `harness/mcp/`). Nothing else without a
  DECISIONS.md entry. The Unsloth LoRA training stack
  (unsloth/peft/trl/torch, DECISIONS 2026-07-23) is permitted only inside the
  sibling `training/` tool with its own environment; it is never added to
  `pyproject.toml` and never importable from `harness/`. Live-session
  harvesting for that adapter is permitted only through the mandatory
  redaction-and-abstraction pipeline of
  `docs/design/DESIGN_LORA_LIVE_HARVEST_AMENDMENT.md` §3 (amended 2026-07-23,
  reopening and answering the deletion question); sensitive-tier turns are
  excluded whole and verbatim user content never enters the weights.
- All SQLite access goes through `harness/store/`. No raw SQL elsewhere.
- The three transaction contracts in BUILD_SPEC §5.1 (turn commit,
  supersession, deletion) are inviolable — never split them.
- Never log or store secret values; the secrets detector rejects inputs and
  memory writes, and redacts tool observations in place (re-scan backstop,
  density cutoff, ratified 2026-07-19); events record only the pattern name.
- Structured LLM output only via `response_format json_schema`; never parse
  JSON out of free text.
- Respect the stop lines in BUILD_SPEC §9, BUILD_SPEC_PHASE3 §9,
  BUILD_SPEC_PHASE4 §9, BUILD_SPEC_PHASE5 §9, and BUILD_SPEC_PHASE6 §9. Do
  not build ahead of the spec; Phase 3 items stay forbidden until its entry
  gate passes, Phase 4 Part I proceeds only in M13→M16 order, Phase 4
  Part II items stay forbidden until their metric triggers are recorded per
  its §7.1 protocol, and Phases 5 and 6 amend prior stop lines only as
  their §0.2 sections name — every bullet not named there remains in force.
- Respect `BUILD_SPEC_PHASE7.md` §9 and its zero-amendment rule: ingestion
  occurs only inside dispatched task actions, external content is inert data,
  and external memory has no automatic path over human facts or into core.
- Artifact-memory distillation stays deterministic and closed. Its eligible
  set is a hardcoded allowlist in two places that MUST agree: the
  `{None, "calendar_event"}` check in `harness/tools/registry.py` and the
  tool-name tag in `harness/mcp/manager.py`. `[artifact_memory]` config narrows
  that set; it never widens it. Adding an artifact type or an LLM-backed
  projector is a new capability needing a DECISIONS.md entry first (as Stage D
  got on 2026-07-25), and no tool may opt itself into memory through its own
  output.
- Answer claims verify values, not citations. The model may never supply prose
  that reaches memory: the proposal schema carries no free-text field, stored
  values are rendered by `harness/memory/answers.py` from the verified receipt
  field, and only numbers, booleans, and timestamps are citable. Do not add a
  string kind, a prose field, or a span-only check — each one reopens either
  the injection path or the entailment gap the typed design exists to close.
- Respect `BUILD_SPEC_PHASE8.md` §9 and its zero-amendment rule: no automatic
  memory deletion for any lifecycle reason, no model-initiated contradiction
  resolution, no partition context from model output or retrieved content,
  digests are pull-only, and no ranking change while
  `[lifecycle].enabled = false`.
- Respect the Phase 9–12 stop lines (`BUILD_SPEC_PHASE9.md`–
  `BUILD_SPEC_PHASE12.md`, each §9) and treat their §0.2 amendments as
  inoperative text: until a phase's machinery is built and operator-ratified
  per its own spec, external mutations keep `confirmation_policy: "always"`,
  scheduled confirmation-gated actions park, push notices carry template name
  and status only, and tasks originate only from explicit requests or
  ratified schedules. Building any Phase 9–12 item before its entry gate
  passes is itself a stop-line violation — specifically including Phase 9
  M36/M37, which are gated as above.
- Phase 9 §9 in force now that M35 exists: eligibility never creates, widens,
  or reinstates a grant; no trust transfer across tools, shapes, or servers;
  no grant/ledger state in model context, tool descriptions, or observations;
  no wildcard, regex, or open-ended shapes, and no shape or budget edit-in-
  place. The ledger is computed from receipts and corrections at read time and
  is never self-reported by the model.
- Tests use `llm/fake.py` and a temp DB. Never call real endpoints in the
  default suite.

## Environment notes
- Generation server (llama.cpp, OpenAI-compatible): http://peter-sys:11235
  (systemd unit `llama-gen.service`)
- Embedding server (llama.cpp --embedding, CPU GGUF): http://peter-sys:8888
  (systemd unit `llama-embed.service`)
- Both are external processes; the harness must start and pass all offline
  tests without them. The production harness runs in the `nous` Docker
  container (compose project in this directory); rebuilding the image is
  part of deploying any harness or `servers/` change.
