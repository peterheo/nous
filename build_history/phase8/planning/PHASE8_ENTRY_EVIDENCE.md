# Phase 8 Entry Evidence — Pending

- **Measured:** 2026-07-22T19:44:52Z
- **Baseline:** `8587c392ee196897d3534740f7906c592a6e3c72`
- **Status:** **NOT ACCEPTED** — evidence collection and gate preparation only
- **Authority:** `docs/specs/drafts/BUILD_SPEC_PHASE8_DRAFT.md` remains an
  unratified draft. This memo does not open M30, authorize M31, confirm a
  placeholder, or amend a stop line.

## Entry-gate measurements

Measurements came from read-only SQL against the production SQLite database
in the running `nous` container after migration 0008.

| Draft requirement | Measurement | Verdict |
|---|---:|---|
| `[ingest].enabled = true` for at least 28 days | First durable external memory at `2026-07-22T18:20:21.477097Z` | **PENDING** |
| At least 100 external-provenance memories | 15 | **PENDING (15/100)** |
| Demonstrably time-bounded memories | 2 external Calendar rows | EVIDENCED |
| At least one real external contradiction, with row ids | Two rescheduled-Calendar slot pairs below | OPERATOR CONFIRMATION PENDING |
| Evidence memo | This file | PRESENT, NOT YET ACCEPTED |
| M30 governance and operator re-ratification | Not performed | **PENDING** |

The live store contained 77 total memories, 7 ingested items, and 2 active
ingestion sources. Its 15 external memories comprised 8
`external_calendar` and 7 `external_document` rows. The most recent external
memory was created at `2026-07-22T19:11:15.714493Z`. There were zero
`memory_review` rows with reason `contradiction`.

If the operator retains the draft's 28-day placeholder and ingestion remains
enabled continuously, the earliest possible duration acceptance is
`2026-08-19T18:20:21.477097Z`. This timestamp is derived from the first
durable external memory; the configuration change was committed later, so the
row is the earliest durable production evidence currently available.

## Time-bounded rows

The existing supersession contract already gave the two old observations a
finite validity interval:

| Memory id | Subject | `valid_from` | `valid_until` |
|---|---|---|---|
| `mem_c8c8f850` | `calendar.event.interview_blend_start` | `2026-07-22T19:10:57.090935Z` | `2026-07-22T19:11:05.995515Z` |
| `mem_4581ba40` | `calendar.event.interview_blend_end` | `2026-07-22T19:10:57.091137Z` | `2026-07-22T19:11:05.996401Z` |

These are demonstrably time-bounded because each old Calendar observation was
closed when a later observation of the same event slot arrived.

## Candidate real contradiction

One real Calendar event was rescheduled, leaving two incompatible
external-to-external observation pairs:

| Slot | Old row and value | New row and value |
|---|---|---|
| Start | `mem_c8c8f850` — `2026-07-14T16:30:00-04:00` | `mem_9e6f9e27` — `2026-07-15T15:00:00-04:00` |
| End | `mem_4581ba40` — `2026-07-14T17:00:00-04:00` | `mem_4b015f91` — `2026-07-15T15:30:00-04:00` |

The new rows name the old rows in `supersedes`; no automatic contradiction
resolution path was added. At M30 the operator must explicitly decide whether
a rescheduled external event satisfies the draft's intended meaning of a
"real contradiction." This memo recommends **yes**: the observations make
mutually incompatible claims about the same two slots, and the existing
supersession machinery had to reconcile them.

## Verification and posture preparation

The following work was completed without beginning Phase 8:

- Phase 7 exact-tool MCP ingestion hardening was committed as `8587c39`.
- A disposable Python 3.12 owning runtime reported **464 passed, 2 live tests
  deselected** for the full offline suite. Repository-wide Ruff lint and
  formatting checks passed.
- The second-disk restore drill used
  `harness-20260722T033003Z.db`; `PRAGMA integrity_check` returned `ok`.
  The snapshot predates migrations 0007–0008 and the first production
  ingestion, as expected for the 03:30 UTC daily recovery point. Current live
  counts were recorded separately for point-in-time comparison.
- The Firecrawl isolation unit is enabled and active; all six containers are
  up; the API listens only on `127.0.0.1:3002`; and every expected INPUT and
  DOCKER-USER rule exists. All private targets were reachable from the host.
  Direct fetches from the API container to LAN, tailnet, and bridge-gateway
  targets timed out, while `https://example.com` returned HTTP 200. Firecrawl's
  outer scrape envelope misleadingly returned `success: true` for a private
  literal, so the MCP server was disabled immediately. Cache-busting inspection
  showed inner metadata `statusCode: 403`, an explicit private-address error,
  and zero content; the server was re-enabled only after the direct network
  probes confirmed the independent firewall layer. No private fetch succeeded.
- Live confirmation enforcement measured **51/51** terminal gated executions
  with `confirmed_at` present and **0 violations**, exceeding the monitoring
  row's 20-execution revisit threshold. Three unconfirmed pending actions had
  not executed.
- A value-safe scan of all mounted credential components found zero occurrences
  in the SQLite database, WAL, or SHM files.
- At `2026-07-22T19:50:47Z`, the operator verified in Google Cloud Console that
  the OAuth consent application's Publishing Status is **In production**. This
  closes the previously missed pre-attach Testing-expiry check.
- Reminder checks reported adapter health OK, zero unresolved suspected misses,
  zero pending/stuck/failed pushes, and zero Vikunja webhook delivery failures.
- The production schedule and task-template stores were empty. The four MCP
  server purposes and policy/snapshot states were reviewed; relaxed policies
  were either current or absent, and the Calendar schema change remains on
  deny-biased defaults.

## Remaining blockers before M30

1. Preserve uninterrupted production enablement evidence until the confirmed
   duration threshold matures and the external corpus reaches the confirmed
   minimum.
2. Refresh the Phase 2–7 posture reports at the actual entry ceremony. The
   committed reports are historical PASS records, but Phase 7's current report
   predates live ingestion and must not be cited as a fresh entry measurement.
3. Review every `RISKS.md` row again at the actual gate and re-run the Phase 4
   Part II trigger measurements. This preparation closed the confirmation
   monitoring threshold and refreshed the operational checks; it is not the
   entry-time operator review.
4. At M30, confirm or replace the draft placeholders: 28-day duration,
   100-memory minimum, 30-day volatile horizon, 180-day seasonal horizon,
   90-day staleness half-life, and 20-item digest cap.
5. Only after all blockers are green: add the three Phase 8 risks, write the
   `DECISIONS.md` ratification, amend `CLAUDE.md`, rename the draft to
   `BUILD_SPEC_PHASE8.md`, merge the documentation-only M30 record, and then
   begin M31 test-first.
