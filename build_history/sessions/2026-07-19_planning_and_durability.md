# Session Record — Design, Forward Planning, and Durability

- **Span:** 2026-07-19 into 2026-07-20, on peter-sys
- **Character:** a design-and-planning session, not a milestone build.
  Most output is draft (no authority); the concrete built-and-shipped
  work is the backup tooling and the documentation. One item (GCal)
  crossed from draft into ratified-for-implementation and was verified.
- **Why this record exists:** the session produced a lot of forward
  material at once. This file is the honest ledger of what each
  artifact's authority status actually is, so a later reader does not
  mistake a draft for a decision.

## 1. Authority-status ledger (read this first)

| Artifact | Status | Notes |
|---|---|---|
| `DESIGN_GCAL_MCP.md` | **Ratified for offline implementation** (not attachment) | Operator directed implementation; §10 answered as proposed. No credential, server row, or policy created. Live attach still needs a separate operator act. |
| `servers/gcal_bridge.py` + `tests/servers/test_gcal_bridge.py` | **Built and verified** (commit `f16c636`, committed outside this session's edits) | 11/11 tests pass; conformance to design confirmed; part of full green suite. |
| `BUILD_SPEC_PHASE8..12_DRAFT.md` | **Draft — no authority** | Evidence-gated entry, exhaustive stop lines, local-model discipline. Ratified only phase-by-phase at entry time. |
| `DESIGN_VOICE_IO.md` | **Draft — no authority** | Zero spec amendments by design. |
| `DESIGN_MOBILE_APP.md` | **Rationale** for the mobile spec | Platform questions resolved: iOS, Expo. |
| `BUILD_SPEC_MOBILE.md` | **Draft — normative on ratification** | `MB1–MB5` milestones; zero stop-line amendments. |
| `deploy/backup/*` | **Built and shipped**, not yet enabled | Tooling only; enabling is an operator act. |
| Backup + session documentation | **Written and pushed** | This file, plus `build_history/operations/DURABILITY_WORKSTREAM_B.md`. |

Nothing in this session amended `CLAUDE.md`, `DECISIONS.md`, or any
stop line. The GCal `DECISIONS.md` ratification entry (`f16c636`'s
basis) was recorded outside this session's edits.

## 2. What happened, in order

1. **GCal MCP design.** Drafted `DESIGN_GCAL_MCP.md` on the Exa/
   Firecrawl bridge precedent: narrow stdlib stdio bridge, one pinned
   calendar, four tools (`list_events`, `get_event`, `create_event`,
   `update_event`), no attendees field and `sendUpdates=none` so no
   third-party email boundary is crossed, `create_event` idempotent via
   caller-supplied id enabling the `verifiable` receipt class, OAuth
   with `calendar.events` scope only. §10 posed the real decision
   (reads+writes vs reads-only). Later ratified for implementation.

2. **Roadmap discussion (no artifacts).** Nearest-first queue: commit
   working tree, run the GCal pipeline, Exa keep/drop trial (due
   2026-08-02), the un-enabled `firecrawl-isolation` unit, activation
   of dormant Phases 6/7, and durability.

3. **MCP server recommendations (no artifacts).** Proposed Gmail
   **draft-first** (`search`/`get`/`create_draft`, no send in v1 — send
   is irreversible, third-party-facing, injection-exposed, and lacks an
   idempotency key for `verifiable`), Google Contacts read-only as the
   name→email enabler, and explicitly *not* messaging or todo servers
   yet. Sequencing: GCal → Contacts → Gmail read+draft → live for weeks
   → decide on send with evidence.

4. **"What's next after MCP" (no artifacts).** Three tracks from v6
   §16: turn on built-but-dormant Phases 6/7; operations hardening
   (backups above all, stdio sandbox); Phase 8 memory lifecycle. Argued
   backups should come first.

5. **Phase 9 vision, then the five draft specs.** Framed Phase 9 as
   earned autonomy, then wrote `BUILD_SPEC_PHASE8..12_DRAFT.md`:
   memory lifecycle, earned-autonomy standing grants, long-horizon
   goals, initiative (assistant-originated communication), reflective
   governance. Stop-line amendment counts 0/2/1/1/0. Milestones
   M30–M48.

6. **Voice and mobile designs.** `DESIGN_VOICE_IO.md` (local whisper.cpp
   + Piper as host engines behind thin proxy routes; audio never
   persisted; confirmation never vocal). `DESIGN_MOBILE_APP.md` (RN,
   tailnet-only, companion-scoped tokens, biometric-gated confirmation).
   Surfaced a real finding: the M2 bearer-skip on 127.0.0.1 + tailscale
   serve would expose an unauthenticated operator API — fixed as the
   always-bearer precondition.

7. **Decoupling audit.** Verified the CLI is already a thin HTTP client
   and all capability lives behind the gateway — the requested
   platform-agnostic decoupling is the existing architecture. Named
   three gaps: auth scoping, missing `GET /sessions`, no streaming.
   Solutions discussed; folded into the mobile design §7.

8. **Mobile build spec.** `BUILD_SPEC_MOBILE.md` (iOS, Expo managed),
   `MB1–MB5`, with the normative companion-scope route table, fail-
   closed config coupling, confirmation-from-durable-record contract,
   and an app-side dependency allowlist.

9. **GCal verification.** Ran the suite in the project venv (system
   Python lacked `mcp`): GCal 11/11, full suite **427 passed, 2
   deselected**, ruff clean. Confirmed conformance (four tools, no
   attendees/delete, pinned calendar, derived-token redaction,
   idempotent create) and the governance records.

10. **Project assessment.** Honest read: governance is genuinely
    load-bearing and the architecture aged well; the two real enemies
    are (a) durability — heavy integrity investment protecting an
    unbacked-up single file — and (b) building outpacing using (Phases
    6/7 never enabled). Recommended: backups, attach GCal, enable
    schedules, then *live with it* for weeks.

11. **Local-model revision of the drafts.** Added a `§0.3 Local-model
    discipline (MUST)` to all five phase drafts: every resident-model
    call enumerated, deterministic-first, small schema-constrained
    output, conservative fallback, no assumed upgrade. Heaviest change
    in Phase 12 (drafting narrowed from design docs to structured
    memos, design-doc drafting deferred behind a quality trial); Phase 9
    confirmed to add zero model calls.

12. **Durability fixes.** Audited (findings in the Workstream B doc),
    then: pushed 41 backlogged commits + the session's work; built the
    `deploy/backup/` tooling; wrote the documentation. See §3.

## 3. Concrete changes committed this session

- `4aeb435` — Phase 8–12 draft specs.
- `4959793` — voice + mobile designs, mobile build spec.
- `076cd3b` — Workstream B backup tooling (`nous-backup.sh`, systemd
  service/timer, restore-drill script, README).
- `59eadc7` — durability documentation.
- (`f16c636`, GCal bridge, predates these commits and was verified, not
  authored, here.)

All pushed to `origin/main` (previously 41 commits behind — the paper
half of durable state existed only on this disk until this session).

## 4. Open items and next steps (nothing here is done-and-forgotten)

- **Durability completion:** GPG key ceremony, enable the timer, off-
  machine rsync leg + its `DECISIONS.md` entry, first restore drill.
  Only then is Workstream B done. (`DURABILITY_WORKSTREAM_B.md` §4.)
- **GCal live attach:** operator-directed ceremony, image rebuild,
  OAuth consent, credential placement, `LIVE_GCAL_ATTACH.md`.
- **Exa keep/drop trial:** decision due in `DECISIONS.md` by
  2026-08-02.
- **`firecrawl-isolation` systemd unit:** still not enabled (rules live
  but not reboot-durable).
- **Activation decisions:** Phases 6 and 7 remain dormant by switch.
- **All draft specs** await evidence-gated, per-phase ratification;
  the mobile and voice designs await operator ratification. None may be
  built on the strength of this session alone.

## 5. The one caution this session earned

The session itself demonstrated the assessment's second concern:
enormous forward output (one repair verified, one bridge, five phase
drafts, two designs, one build spec, ops tooling) against zero new
days of real usage. The draft-status discipline and evidence gates are
what keep that safe. The highest-value next action is not more
building — it is enabling backups and then *using* nous long enough for
the trust clocks and usage evidence the later phases require to start
accumulating.
