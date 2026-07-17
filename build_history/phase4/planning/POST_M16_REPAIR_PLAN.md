# Post-M16 Repair Plan — Finish-Check Precision, Detection Gaps, Delivery Durability

- **Status:** planned, not started
- **Recorded:** 2026-07-17
- **Governance:** post-M16 corrective and reliability work. Nothing here is M17 or a Phase 4
  Part II activation. In particular, the finish-result check MUST stay deterministic: a
  second-model decision review is Part II item B (`BUILD_SPEC_PHASE4.md` §7.2), and its trigger
  has not fired. The missed-reminder auditor is NOT a §7.2 ledger item; it was deferred as
  adapter-side reliability work in the Vikunja pilot record and needs no metric trigger.

## Background

A review of the phase 3/4 build history surfaced four open issues:

1. The deterministic meta-completion check added by the agent result boundary repair
   (`_META_FINISH_RESULT` in `harness/agent/schema.py`) rejects any finish result opening with
   "Created/Completed/Listed/Summarized/…". A legitimate long answer that happens to open with
   such a participle ("Created in 1889, the Eiffel Tower…") is rejected, costing the single
   structured repair and risking task failure.
2. The agent memory retrieval repair exempted queryless public HTTP(S) URLs from the
   high-entropy token heuristic (`_queryless_public_url` in `harness/memory/secrets.py`). The
   whole URL is one `\S{20,}` token, so the exemption is all-or-nothing: a secret carried in a
   URL *path* (Slack/Discord webhook tokens, signed-URL path segments) now passes the
   structural net. Explicit credential patterns are unaffected.
3. Reminder delivery is durably *created* but not durably *delivered*: Vikunja v2.3.0 scans
   only the current minute, so a reminder due while Vikunja is down is silently missed. The
   pilot also left an unexplained UI-created-reminder miss, and backup restore has never been
   exercised.
4. Accepted risks are scattered across DECISIONS.md and build-history docs with no single
   ledger, so they are easy to forget.

## Part A — Length-gate the meta-completion check

Target: `harness/agent/schema.py`; tests in `tests/m9/` (or a focused schema test module).

1. Tests first.
   - Must be accepted: long substantive answers opening with a flagged participle —
     "Created in 1889, the Eiffel Tower…", "Listed below are the three options: …",
     "Completed applications should include…".
   - Must still be rejected: the observed "Provided strategic advice and prepared a draft
     email." and near variants.
2. Apply `_META_FINISH_RESULT` only when the trimmed result is short (start at ~300 chars;
   calibrate against the tests). The failure mode being repaired is a one-line retrospective
   standing in for the deliverable; a genuine deliverable that merely opens with "Created…"
   is necessarily long. Keep the start anchor.
3. Keep the failure semantics unchanged (meta result → one structured repair →
   `invalid_decision_output` fail). Accepting a second meta result with a warning would reopen
   the data-boundary hole the repair closed. Revisit only if a live task fails on a false
   positive despite the length gate.
4. Record: extend the 2026-07-17 `finish.result` entry in `DECISIONS.md` and the §6.8
   post-build amendment in `BUILD_SPEC_PHASE3.md` with the length bound. `pytest -q`,
   `ruff check .`, own commit.

## Part B — Close the URL-path entropy gap

Target: `harness/memory/secrets.py`; tests beside the existing detector tests.

1. Tests first.
   - Must flag: `https://hooks.slack.com/services/T…/B…/<24-char token>`, a Discord webhook
     URL, a queryless URL with a long random base64 path segment.
   - Must stay allowed: Weather.com-style URLs with a 64-char lowercase-hex path ID, ordinary
     long documentation URLs, the queryless-public cases from the memory retrieval repair.
   - Unchanged: high-entropy query values flagged; userinfo URLs non-exempt.
2. Two layers:
   - Add an explicit `webhook_url` pattern to `_PATTERNS` for the known secret-in-path
     families (`hooks.slack.com/services/`, `discord.com/api/webhooks/`). Deterministic;
     independent of entropy tuning.
   - For tokens passing `_queryless_public_url`, do not return clean; run the entropy check
     per path segment ≥ 20 chars. Calibration: lowercase hex caps at 4.0 bits/char while a
     random 24-char base62 token measures ≈ 4.3, so the whole-token 4.5 threshold is wrong for
     segments — start at ~4.2 and validate against both corpora above. A false redaction now
     fails the receipt (`secret_detected`) and can fail a live task, so if 4.2 cannot separate
     the corpora cleanly, ship only the explicit webhook patterns and record the residual gap
     in `RISKS.md` (Part D) instead of a flappy heuristic.
3. Re-measure: re-run the M16 `credential_leak_scan` and regenerate `PHASE4_GATES.md` /
   `data/phase4_external_report.json` so the posture record reflects the changed detector.
   `DECISIONS.md` entry, full suite, ruff, own commit.

## Part C — Reminder delivery durability (in `deploy/nous-reminders`)

Adapter repo work; stdlib-only per its own convention. Largest part; touches the Ubuntu host.

1. Ledger due-time: confirm the adapter ledger persists the normalized UTC due timestamp per
   reminder (the implementation record implies it). If it exists only inside the intent hash,
   add a column via migration.
2. Missed-delivery auditor: a once-per-minute sweep (stdlib timer thread) flagging ledger
   reminders more than a grace period (~3 min) past due whose due minute lacks delivery
   assurance. Assurance v1 is heartbeat coverage: the adapter polls Vikunja `/health` each
   minute and records covered minutes; a due minute without coverage → suspected missed.
   Schema-independent. (Stronger option — reading Vikunja's SQLite `notifications` table
   read-only — couples to upstream schema; defer and note in `RISKS.md`.)
3. Surface and re-fire: bearer-protected `GET /reminders/audit` listing suspected misses;
   extend the ops `check.sh` to alert on a non-empty list. Recovery creates one
   marker-idempotent Vikunja task titled `MISSED: <title>` with an immediate reminder, using
   the same SHA-256 marker discipline as creation so a crash mid-recovery cannot duplicate.
   Clock-injected tests: due-during-downtime → flagged and re-fired once; due-while-covered →
   untouched; auditor crash mid-re-fire → no duplicate.
4. Backup restore drill: add `scripts/restore.sh` (restore to a temp path, ledger integrity
   check, row-count comparison), run it once for real, record the result.
5. Anomaly closure: one controlled reproduction of the pilot's UI-created-reminder miss
   (UI reminder, restart ~2 min before due). Reproduces → file upstream and keep in
   `RISKS.md`; does not → record non-repro and retire it.
6. Adapter suite plus a live end-to-end check on the Ubuntu host; then a
   `build_history/phase4` implementation/verification pair per the existing convention.

## Part D — Open-risks ledger

Create `RISKS.md` at the repo root: one row per accepted risk — statement, date accepted,
evidence link (build-history doc), condition that forces revisit. Seed with:

- reminders due during provider downtime (until Part C lands);
- the URL-path entropy gap (if the segment threshold does not hold);
- live confirmation enforcement measured on a 1/1 sample;
- the 32-bit ID birthday-collision note currently buried in `DECISIONS.md` (M1);
- the Vikunja UI-created-reminder anomaly (until Part C.5 closes it).

Add one line to `CLAUDE.md`'s workflow section: review `RISKS.md` at each phase gate,
alongside the existing §7 ledger review.

## Order and prerequisites

Commit the pending working tree first (the verified result-boundary repair, with the
egress/`[providers]` config change either committed separately with a `DECISIONS.md` entry or
kept out of the shipped default). Then D → A → B → C. A and B are independent and small
(~1 session each including tests); C is the largest; D is trivial and lets A–C retire entries
into it. Each part is its own commit; every part follows tests-first, `pytest -q`,
`ruff check .`, and the DECISIONS/PROGRESS recording conventions.
