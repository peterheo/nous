---
name: phase-posture
description: The current posture of every Nous build phase — which are built, which entry gates were waived and when, which config switches are on, and which §0.2 stop-line amendments are operative versus inoperative text. Load before writing, enabling, or reasoning about anything in a phase's scope: grants and the trust ledger, initiative and push notifications, lifecycle and digests, ingestion and external memory, mobile tokens and companion route classing, schedules acting unattended, confirmation policy and parking. Also for "can I build X yet", "is this phase's gate open", "does this need operator ratification", "why did this action park".
---

# Phase posture

A convenience summary at authority level 3. `docs/specs/BUILD_SPEC_PHASE<n>.md`
§9 is the normative source and wins on any conflict; every claim below is a
restatement of one. Phases 1–7 are complete and their stop lines remain in force
unamended.

| Phase | Status | Normative stop lines |
|---|---|---|
| 8 lifecycle | built; enabled 2026-08-17, gate re-waived on duration | `BUILD_SPEC_PHASE8.md` §9 |
| 9 grants | complete and live; gate waived 2026-08-05 | `BUILD_SPEC_PHASE9.md` §9 |
| 10 | unbuilt — do not build | `BUILD_SPEC_PHASE10.md` §9 |
| 11 initiative | live 2026-08-07, one class ratified; gate waived 2026-08-06 | `BUILD_SPEC_PHASE11.md` §9 |
| 12 | unbuilt — do not build | `BUILD_SPEC_PHASE12.md` §9 |
| 13 engineering | ratified 2026-08-16, M49–M53 built and deployed; **enabled 2026-08-18, zero project rows**; M54 offline half done, §8.1 ceremony owed | `BUILD_SPEC_PHASE13.md` §9 |
| Mobile MB1–MB4 | built; MB5 voice + hardening implemented, physical ceremonies pending | `BUILD_SPEC_MOBILE.md` §5.1, §9 |

Phases 7, 8, and 12 amend zero stop lines. Phase 13 amends four, the most of
any spec, and is the only one that amends another spec's *amendment*.

## Phase 8 — lifecycle

**Enabled 2026-08-17** by operator direction (`[lifecycle].enabled = true`),
discharging the 2026-07-24 waiver's re-validation duty (DECISIONS.md). The
count gate cleared at 310 against 100; the 28-day duration gate was **waived a
second time**, short by two days on the entry memo's anchor. Of the four numeric
thresholds only `volatile_horizon_days` had corpus evidence and it was
**replaced, 30 → 7**; `seasonal_horizon_days`, `staleness_halflife_days`, and
`digest_max_items` are retained provisional and explicitly not confirmed.
Posture-report regeneration is still owed. Validity classification reaches the
external ingest path as of the same day; partition deliberately does not.

No automatic memory deletion for any lifecycle reason, no model-initiated
contradiction resolution, no partition context from model output or retrieved
content, digests are pull-only, no ranking change while
`[lifecycle].enabled = false`.

## Phase 9 — grants and the trust ledger

Complete; entry gate waived 2026-08-05, `[grants].enabled = true`.

Eligibility never creates, widens, or reinstates a grant — every grant is an
operator act through `POST /grants`, which refuses an ineligible pair, an
un-acked MCP snapshot, an outbound-communication data category, and any shape
that is not exhaustively bound. No trust transfer across tools, shapes, or
servers; no grant/ledger/budget state in model context, tool descriptions, or
observations; no wildcard, regex, or open-ended shapes; no shape or budget
edit-in-place (a raise is a new grant). The ledger is computed from receipts and
corrections at read time and is never self-reported by the model. The standing
path may only clear `requires_confirmation` on an action that already required
it; it never adds authority, and the budget is counted from `grant_usage` rows
inside the dispatch transaction, never decremented. Thresholds remain
provisional placeholders until the M34 re-ratification.

## Phase 11 — initiative

Entry gate waived 2026-08-06; landed dormant, then **enabled 2026-08-07** by
operator direction (`[initiative].enabled = true`) so a scheduled mailbox
watcher can reach the operator unasked. That waiver left two acts open and both
are now taken, but only narrowly: **exactly one class is ratified** —
`parked_action_reminder`, priority `timely`, daily budget 3 against a global 6.
The other four classes in `harness/initiative/classes.py` stay unratified, so
nothing else can compose. Ratifying another is a separate operator act.

The class is `parked_action_reminder` rather than `schedule_digest` because
`mcp.gmail.list_messages` carries `confirmation_policy: "always"` and no grant
covers it, so every fire parks at `waiting_for_user` with a pending action. When
that shape becomes grant-eligible the fires will complete instead of parking and
the template should be rebound to `schedule_digest` — templates are created, not
edited, so that is a new template and a new schedule.

Still pull-only in practice: `reserve_delivery` sets `delivered_at` and the
message appears in `initiative inbox`. No push transport, no new provider, no
new egress host.

Initiative is single-recipient (the operator), uses no new provider or egress
host, and never touches third-party communication. Quiet hours are inviolable
with no emergency class. Only a scheduled or goal-originated task action whose
operator-ratified template names an active class may compose; infrastructure
selects class, priority, timing, and budgets. Every message cites resolvable
durable records, retains external provenance, passes the observation-grade
secrets scan, and is mirrored in the inbox. Grant/ledger state is never a source
or rendered field. Enabling initiative and ratifying each class remain separate
operator acts; all thresholds are provisional until evidence-backed M42
re-ratification.

## Phase 13 — engineering capability

Ratified 2026-08-16 by operator direction, entry gate open. M49–M53 are built
and were deployed to peter-sys on 2026-08-17; M54's offline half — the
capability-escalation extension and `docs/gates/PHASE13_GATES.md` — landed
2026-08-18, and the §8.1 live ceremony is owed and is what closes the phase.

**The master switch is on as of 2026-08-18** (`[code].enabled = true`, operator
direction, DECISIONS.md): `edit_file` and `run_command` are registered, `/code/*`
answers, and `/health` carries `code: {sandbox: true}`. There are still **zero
`code_projects` rows**, and a task without a `project_id` is offered neither
tool, so nothing can yet be edited. The two remaining acts — register a root,
then enable it — are separate on purpose, and registration is the ratification
that clears the per-edit confirmation park.

What it opens: file tools resolve against an operator-registered project root
instead of `[workspace].root` — including a checkout of this repository — plus
`edit_file` (exact-string replacement) and `run_command` (a model-authored
shell command inside a `bwrap` sandbox with no network namespace).
Registration is the ratification act and is what clears the per-edit
confirmation park; it grants nothing else.

What stays shut, and is the part most likely to be misremembered:

- No network in the sandbox, ever. Phase 4 §9's egress bullet is deliberately
  not amended — `--unshare-all` means there is no network namespace, so the
  allowlist question never arises, and `tools/egress.py` is untouched. A
  per-project network opt-in would be a new spec, not a config change.
- No write toward `config.toml`, the database file, or spec documents,
  `DECISIONS.md` included. Phase 12 §9's "no path by which model output becomes
  spec, decision, … or gate input" stands. Nous may write code, never the
  authority governing it.
- No self-deployment: no merge to a deployment branch, push, rebuild, restart,
  or container action. Promotion is an operator act by hand.
- No model-facing project management. Nothing may create, enable, or
  reconfigure a project, choose a root, or narrow a protected set; no project,
  root, glob, or snapshot state in model context, tool descriptions, or
  observations.
- No execution outside the sandbox. Missing or broken `bwrap` means
  `run_command` does not register and `/health` degrades — there is no
  `subprocess` fallback and no config key selecting one.
- Not reachable from chat or the phone. `CHAT_TOOLS` is unchanged, and
  `project_id` on `POST /task` is operator-token only.

Two costs are accepted rather than mitigated (§0.3, two `RISKS.md` rows). The
container needs `seccomp`, `apparmor`, and `systempaths` unconfined, trading
container-to-host hardening for sandbox-to-container hardening. And the system
can edit the tests that prove its own boundaries, so a suite run reported by a
Nous task is not evidence — the operator's own run against the merge is.

## Which §0.2 amendments are operative

Phases 10 and 12 §0.2 amendments are inoperative text until each phase's
machinery is built and operator-ratified: tasks originate only from explicit
requests or ratified schedules.

Phase 13's four amendments are operative *as authority* — they are what makes
M50–M54 legal to write — but nothing behaves differently yet. No code exists,
`[code].enabled` defaults to `false`, and the shipped database has zero project
rows, so until a project is registered and enabled every prior rule binds
verbatim: no tool reaches outside `[workspace].root`, and no command runs at
all.

Phase 11's amendment is operative for exactly one class. Message content stays
bounded by `CompositionSource` — class title, goal, task status, tool id, action
status, source refs, and for narrative classes one model field summarizing only
those durable facts. No observation, tool result, or external content reaches a
message: the watcher can report that mail is waiting on a confirmation and never
what the mail said.

Phase 9's two amendments are operative: an external mutation covered by a live
grant executes without interactive confirmation and may do so unattended from a
schedule, within budgets. Everything outside a live grant's exact match keeps
`confirmation_policy: "always"` and still parks.

## Mobile

Ratified 2026-08-07; MB1–MB4 are built. MB5's voice UI, app-switcher privacy
cover, and release-console hardening are implemented, but the mobile and voice
physical-phone ceremonies have not run, so neither MB5 nor mobile v1 is green.
The app lives in the separate `nous-mobile` repository and no device build has
been verified. The harness and mobile voice implementations are present in the
working trees; harness contract tests and both live gates remain open.

Two token classes only. The operator token reaches everything; the companion
token reaches exactly the routes in `BUILD_SPEC_MOBILE.md` §5.1, and every route
not in that table — including every route added later — is operator-only. A
companion request to an unclassed route returns 404 byte-identical to a
nonexistent route; a missing or invalid token returns 401. Classing is
deny-by-default and lives in one table (`COMPANION_ROUTES` in
`harness/api/dependencies.py`, transcribed a second time in
`tests/security/test_companion_scope.py`); widening it needs a spec amendment.
Widened 2026-08-18 (§0.2 item 7, operator direction): memory and core memory,
ingestion sources and the review queue, grants, and lifecycle and initiative
review are companion-classed, reads and writes. Three acts inside those
surfaces stay operator-only because they forfeit or confer standing authority —
`POST /grants/corrections`, `POST /initiative/classes`, and the class
mute/unmute/retire routes — as do `/mcp/*`, `/code/*`, `/schedule*`,
`/template*`, session partition, and the fix list's read and resolve and
escalate routes. The operator
token never reaches a device. No public exposure, no push SDK, no client-side
confirmation queue or replay, and no on-device model, memory, or tool execution.

## Entering a phase

Never build ahead of a spec or its entry gate. A waiver is an operator act
recorded in `DECISIONS.md` — it is never inferred from a phase being convenient
to start. Generated posture reports live in `docs/gates/`.
