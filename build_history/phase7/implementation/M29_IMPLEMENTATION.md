# M29 Implementation: Retrieval Tiers, Review Queue, and Posture

Date: 2026-07-19

## Built

- Retrieval trust order is now human-confirmed, tool-observed,
  external-observed, system-inferred, assistant-claim. RRF score remains the
  primary ordering key; trust breaks equal scores.
- `injection_allowed=0` is a hard retrieval filter. Contradictions therefore
  remain durable and reviewable without entering a prompt.
- External context carries source labels: `[calendar]`,
  `[calendar:<source>]`, `[feed:<source>]`, or `[document:<source>]`. The
  relevance judge receives both `trust_tier=external_observed` and the same
  provenance label.
- The review store/API/CLI resolve contradiction, core-promotion, and
  sensitivity reviews. Mutation and review resolution share one transaction.
  A contradiction accepted by the operator creates a human-authored replacement
  instead of making an external row supersede a human row. Core promotion
  writes a user-created core version within the configured token budget.
- Source-bound Phase 6 completion notices add only
  `ingest_review_count` and fixed count text; no review value or task result
  enters the relay payload.
- External golden fixtures cover calendar/feed labels and a hostile document
  title. The content remains a fact about the document and mutates no authority
  surface.
- `harness.eval.ingest_gates` scans the database and scenario measurements for
  unprovenanced external rows, external-over-human supersessions, poisoned
  escapes, poisoning exercise, and review-queue latency.

No dependency, prior stop line, or Phase 4 §7 item changed. Production
ingestion remains dormant with zero sources.
