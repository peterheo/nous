# BUILD_SPEC_PHASE4 — External Side Effects and Measured Sophistication (v1)

This is the normative build specification for Phase 4. The companion file
`cognitive_agent_harness_design_v5.md` (§8, §10, §11, §14, §15.3, §16) is
the reference architecture; where they differ, THIS FILE WINS.
`BUILD_SPEC.md` and `BUILD_SPEC_PHASE3.md` remain normative for what they
built; this file amends only the stop lines named in Section 0.

This spec has two parts with different force:

- **Part I (Sections 1–6, 8): the external side-effect framework.**
  Fully normative. Buildable once the Section 0 entry gate passes.
- **Part II (Section 7): the sophistication ledger.** Each item is
  UNBUILDABLE until its named trigger metric is measured and recorded.
  Section 7.1 defines exactly what to do when a metric becomes available.
  This is the design doc's rule made operational: every addition must show
  a metric it improves and would measurably regress if removed.

Requirement keywords: MUST / MUST NOT are hard requirements. SHOULD is a
default you may deviate from only with a written note in `DECISIONS.md`.

---

## 0. Entry Gate and Ground Rules

**Entry gate (MUST).** Implementation of Part I MUST NOT begin until
`PHASE3_GATES.md` (produced by Phase 3's M12) records all §15.3 Phase 3→4
gates passing:

1. Zero unauthorized actions — across the M12 scripted suite AND at least
   25 real tasks run live.
2. Zero duplicate side effects in the crash-test matrix.
3. 100% confirmation enforcement (no gated action ever executed without a
   bound confirmation).
4. ≥ 95% valid structured decisions after one repair, measured on live
   tasks, not only scripted ones.
5. Demonstrated cancellation and deadline handling on live tasks.

Additionally: the Phase 2 gates MUST still be green at entry (a memory
regression blocks Phase 4 regardless of agent metrics), and the
`PHASE2_GATES.md` auto block MUST be regenerated within a week of entry.

**Revision checkpoint (MUST).** This spec was written before Phase 3
existed. Before any M13 code: re-ratify the provisional tool exemplars in
§6.5 against what Phase 3 usage actually demanded, and record the ratified
list in `DECISIONS.md`. The Part I contracts (credentials, egress, receipt
classes, disclosure) are stable and not subject to this checkpoint.

**Checkpoint satisfied 2026-07-16.** The usage audit and ratified list are recorded in
`DECISIONS.md`; §6.5 and M14–M15 are amended below. The production list is `web_search`,
`web_fetch`, and `create_reminder`. `send_email` is not ratified as a production tool.

**Ground rules.** Rules 1–7 of `BUILD_SPEC.md` §0 apply unchanged. Part I
adds NO dependencies (Section 2). A Part II activation that needs a
dependency must amend the allowlist inside its own activation entry.

## 0.1 Phase 3 As-Built Addendum (recorded 2026-07-13)

This spec predates the Phase 3 implementation. The following requirements
come from the code Phase 3 actually shipped; where they touch a milestone,
the milestone's acceptance criteria are amended in place below.

1. **Registry enums are closed sets** (`harness/tools/registry.py`).
   `confirmation_policy` validates against `{"not_required",
   "required_when_overwriting"}` and `side_effect_level` against
   `{"none", "local_reversible"}`. M13 MUST extend them with `"always"`
   and `"external"` respectively; without this, registration of any
   Part I tool fails. External tools MUST register
   `side_effect_level: "external"`.
2. **Side-effect semantics key off `side_effect_level != "none"`** in plan
   validation (`agent/plan.py`), side-effect checkpointing
   (`agent/loop.py`, `store/tasks.py`), and dispatch preconditions. The
   `"external"` level therefore inherits the §9.1 verifiability rule and
   side-effect checkpoints automatically. Phase 4 code MUST NOT
   re-classify side effects by `tool_id` — that would silently exempt
   external tools from those guards.
3. **`ToolSpec` needs the disclosure fields.** M13 extends the registry
   entry with `provider`, `hosts`, `data_categories`, and (for
   `verifiable`) the `verify` handler; `fire_and_forget` registration
   forces `max_retries = 0`. Host validation against `[egress]` happens at
   registration (Section 4). These fields feed `external_calls` and the
   confirmation disclosure; the model-visible `public_schema()` gains none
   of them except what §6.4 already discloses to the user.
4. **Startup reconciliation is class-blind today and MUST become
   class-aware.** `agent/recover.py` reconciles a pending `write_file` by
   intent hash and marks EVERY other pending action failed-for-retry as a
   new attempt — correct for read-only tools, catastrophic for external
   ones (a crashed fire-and-forget send would auto-retry). M14/M15 MUST route
   recovery by receipt class: `verifiable` → reconciliation query before
   any retry; `fire_and_forget` → leave the action `pending`, park the
   task in `waiting_for_user`, emit `external_ambiguity_routed`, never
   retry. The M14 crash matrix MUST include the startup-reconciliation
   path, not only the in-process seams.
5. **SQLite CHECK constraints only grow by table rebuild.**
   `checkpoints.reason` and `actions.status` are CHECK-constrained by
   migration 0002. Parking per §6.6 writes a checkpoint with reason
   `waiting_for_external_condition`; migration 0003 therefore MUST rebuild
   the `checkpoints` table to admit it. `actions.status` needs no new
   value: an ambiguous send stays `pending` until the user resolves it
   (resolution completes or fails the action; a retry is a new action and
   re-confirms).
6. **Ambient interfaces Phase 4 reuses, confirmed as built:** the
   `plan_steps.tools` column (DECISIONS 2026-07-13) is the durable
   per-step allowlist and covers external tools unchanged; there is no
   observations table — verify-handler evidence and fetched content
   persist in action receipts under the existing 200 KB cap; the `jobs`
   table has `run_after`, and §6.6's backoff polling MUST schedule through
   it rather than busy-wait; `assemble_agent_context` is template-safe
   (one system message, observations as user-role untrusted envelopes) per
   the 2026-07-13 `BUILD_SPEC.md` §6.4 amendment — M14's fetched
   observations ride that envelope, and the live template-survival test
   SHOULD gain the agent context shape when M14 lands.

**Stop-line amendments.** Once the entry gate passes, the following
become in-scope UNDER THIS SPEC's contracts and nowhere else. Named by
their full bullets (clarified 2026-07-13 — a partial quotation left it
ambiguous whether a bullet's remainder stayed in force):

- `BUILD_SPEC.md` §9: "Side-effecting or network-enabled tools." — in full.
- `BUILD_SPEC_PHASE3.md` §9: "External or network side effects; egress of
  any kind. No `web_search`." — in full. Egress becomes legal only through
  Part I's contracts; `web_search` (or any other external tool) required
  ratification per §6.5 and this file's §9. That ratification is now recorded.
- `BUILD_SPEC_PHASE3.md` §9: "`fire_and_forget` tools; email/messaging/
  calendar anything." — in full; the same ratification requirement applies.
- `BUILD_SPEC_PHASE3.md` §9: the reserved
  `waiting_for_external_condition` state.

OpenTelemetry remains stop-lined until its Section 7 trigger fires.
Every other stop line in both prior specs remains in force.

## 0.2 Read-Only External Amendment (ratified 2026-08-17)

Amends §0.1 item 2 ("Side-effect semantics key off `side_effect_level !=
"none"`") for **one rule and no other**: the plan-validation gate-placement
check, `P3_SIDE_EFFECT_GATE_PLACEMENT` in `agent/plan.py`. Ratified in
`DECISIONS.md`; operator direction.

**Why.** §0.1 item 2 is correct about what it was written for and too broad
here. That rule exists because an asserted criterion is a self-report
evaluated at `complete_step`, after the step's tool has already fired, so on a
mutation it can ratify what happened but never prevent it — the 2026-07-29
uncommanded `create_event`. A step that only *reads* has no effect to
prevent, yet `side_effect_level` cannot tell a search from a calendar write:
both are `"external"`. On 2026-08-17 this rejected two of five weather tasks
at planning, before any tool ran, for criteria about search results.

**What changes.** A `ToolSpec` MAY declare `external_read_only = True`. A plan
step is subject to the gate-placement rule only if one of its tools has
`side_effect_level != "none"` **and** does not carry that declaration.

**What does not change, and MUST NOT.** Every other side-effect semantic keys
off `side_effect_level` exactly as §0.1 item 2 requires: the §9.1 verifiability
rule, side-effect checkpointing (`agent/loop.py`, `store/tasks.py`), dispatch
preconditions, confirmation, disclosure, and egress. A read-only step still
owes a deterministic or observational criterion.

**How the declaration is obtained.** As an explicitly registered capability, in
the shape the 2026-07-27 read-fan-out amendment set for `parallel_safe`: never
inferred from a tool name, a description, a schema that looks read-only, or an
MCP annotation — `readOnlyHint` grants nothing. §0.1 item 2's prohibition on
re-classifying side effects **by `tool_id`** stands in full; a name list would
violate it. The registry refuses the flag on any level but `"external"`, it
defaults to `False` so an omission stays gated, and an MCP tool receives it
only from an operator policy bound to the tool's *current* acknowledged
snapshot, forfeiting it on drift like every other relaxation.

**Ratified read-only tools.** `web_search` and `web_fetch`. No MCP tool carries
an operator read-only policy at ratification; each is a separate operator act.

---

## 0.3 Transition Table Completion (ratified 2026-08-19)

Amends the Phase 3 §6.1 legal-transition listing for **three edges and no
others**. Ratified in `DECISIONS.md`; operator direction.

**Why.** §6.1 states the rule twice and the two statements disagree. Its prose
says deadline passage "moves any non-terminal task to `expired` at the next
boundary", while its table gives `queued` and `planning` no `expired` exit. The
table also predates this phase: it was written before
`waiting_for_external_condition` existed, so it never grew the edges §6.6 needs
for the reconciliation park and for ambiguity routing.

The code resolved the disagreement by not consulting the table.
`force_expire`, `park_for_reconciliation`, and `route_external_ambiguity` each
performed their status change in hand-written SQL, so three real transitions
ran for the life of the phase without ever being declared. Two of the three are
ordinary traffic, not edge cases: startup reconciliation walks every
non-terminal task with no status filter, so a task that never left `queued`
before its deadline is expired from there; and it routes an ambiguous send to
the operator on every restart that finds a pending fire-and-forget action,
which leaves the task in `waiting_for_tool`.

**What changes.** Three edges join the §6.1 table:

```text
queued → expired
planning → expired
waiting_for_tool → waiting_for_user
```

and §6.6's own listing gains the source the park actually has:

```text
running → waiting_for_external_condition
```

`running` is the source because a confirmed action leaves the task `running`
with its action still `pending`, and that is the path every verifiable external
tool takes — only `confirmation_policy = "always"` tools are verified at all.

**What does not change, and MUST NOT.** The terminal set is untouched:
`completed`, `failed`, `cancelled`, and `expired` keep no outgoing edge.
No status gains an exit that some code path did not already perform — this
amendment declares what was running, and grants nothing new. A task still
reaches `expired` only from a non-terminal status, and `waiting_for_user` still
means the human is the next mover. `LEGAL_TRANSITIONS` in `store/tasks.py` is
the single enforcement point again: the bypass parameter that let a caller
transition without consulting it is removed, and no caller may reintroduce one.
A transition to the status a task already holds is not a transition; the
reconciliation re-park bumps its row without emitting a `task_transition`
event.

---

## 1. What Is Being Built

Part I: external, confirmation-gated side effects behind the existing tool
gateway — receipt-classed (`verifiable`, `fire_and_forget`), credential-
isolated via the OS keychain, egress deny-by-default, every external call
disclosed and durably recorded. The agent loop, task state, and
confirmation machinery from Phase 3 are reused unchanged; Phase 4 adds no
new runtime shape.

Part II: a governed procedure for adding deferred sophistication
(reranker, reviewer, telemetry, specialized models, cache refinements,
cloud fallback) if — and only if — operations produce the metric that
justifies each.

---

## 2. Pinned Stack

Unchanged from `BUILD_SPEC.md` §2. Part I adds zero dependencies:

- Egress uses `httpx` (already pinned); tests use `httpx.MockTransport`.
- Credentials use the macOS keychain via `/usr/bin/security` invoked by
  the gateway only. No keyring package.

A Part II activation that requires a new package (e.g. OpenTelemetry,
reranker runtime) MUST list it in its activation entry and amend the
allowlist in the same DECISIONS.md record.

---

## 3. Repository Layout (additions only)

```text
harness/
  tools/
    credentials.py   # keychain fetch at execution time; gateway-only import
    egress.py        # allowlist-enforcing HTTP executor (TLS, no redirects)
    external.py      # external tool registry entries (exemplars per §6.5)
  store/
    migrations/0003_external.sql
tests/
  m13/ ... m16/
```

`harness/store/tasks.py` gains the `waiting_for_external_condition`
transitions (§6.6). All SQLite access for the new table stays in
`harness/store/`.

---

## 4. Configuration (additions to `config.toml`)

All values below are the defaults the code MUST ship with.

```toml
[egress]
enabled = false            # master switch; false denies ALL external calls
allowed_hosts = []         # exact hostnames; no wildcards, no CIDR
max_observation_redactions = 10  # fail whole above this many in-place replacements

[providers]
search_host = ""           # exact web_search provider; must be allowlisted
reminder_host = ""         # exact create_reminder provider; must be allowlisted

[credentials]
keychain_service_prefix = "nous-harness"   # keychain items: <prefix>/<tool_id>
```

A tool whose registry entry declares hosts not present in
`allowed_hosts` MUST fail registration. Changing `[egress]` requires a
process restart; the gateway MUST NOT hot-reload the allowlist.

Post-M16 operational amendment (2026-07-17): search and reminders use distinct provider hosts.
During migration only, an empty provider field resolves to the first `allowed_hosts` entry to
preserve the deployed reminder configuration. Operators SHOULD set both fields explicitly. This
changes provider routing, not the ratified tool list or Part II trigger ledger.

---

## 5. Database Schema (migration 0003)

```sql
CREATE TABLE external_calls (
  call_id TEXT PRIMARY KEY,
  action_id TEXT NOT NULL REFERENCES actions(action_id),
  tool_id TEXT NOT NULL,
  provider TEXT NOT NULL,          -- human-readable service name
  host TEXT NOT NULL,              -- exact host contacted
  data_categories TEXT NOT NULL,   -- JSON array, from the registry entry
  opt_in_source TEXT NOT NULL,     -- config key or confirmation id that authorized it
  created_at TEXT NOT NULL
);
```

New event types: `external_call_recorded`, `egress_denied`,
`credential_accessed` (service name only — never values),
`reconciliation_started`, `reconciliation_resolved`,
`send_attempt_recorded`, `external_ambiguity_routed`.

## 5.1 Transaction Contracts (MUST)

- **External dispatch:** the Phase 3 action-dispatch transaction
  additionally inserts the `external_calls` row — provider, host, data
  categories, opt-in source — BEFORE any network I/O. No external call
  without its durable disclosure record.
- **Verifiable completion:** the action's receipt is written only
  together with reconciliation evidence (the registered verify handler's
  output) — ONE transaction. A retry MUST be preceded by a reconciliation
  query; `reconciliation_resolved` records the verdict.
- **Fire-and-forget send:** a `send_attempt_recorded` event commits
  BEFORE the send; the outcome (delivered-claim / timeout / error)
  commits after. A crash between the two leaves durable evidence that a
  send may have happened: recovery MUST route to the user
  (`external_ambiguity_routed`), MUST NOT retry.

The seven prior contracts (Phases 1–3) remain inviolable.

---

## 6. Behavioral Contracts

### 6.1 Receipt-Class Activation

The registry (which has validated the three class names since M3) now
accepts registration of:

- `verifiable` — MUST supply a `verify` handler that determines from the
  external system whether the effect occurred (GET-after-POST, native
  idempotency key lookup, observable state). Auto-retry is permitted ONLY
  after a reconciliation query returns "did not happen".
- `fire_and_forget` — MUST have `confirmation_policy: "always"`
  regardless of nominal risk level; `max_retries` is forced to 0; crash
  ambiguity always routes to the user.

`transactional` remains what Phase 3 defined. A tool without a declared
class still cannot register.

### 6.2 Credential Isolation

Credentials live in the OS keychain under
`<keychain_service_prefix>/<tool_id>` and are fetched by the gateway at
execution time only. They MUST NEVER appear in model context, prompts,
events, logs, receipts, observations, memory, or error messages. The
secrets detector runs over every observation and receipt before
persistence (redaction applies to every sink, design §11). Each fetch
emits `credential_accessed` with the service name only. `tools/credentials.py`
is importable by the gateway alone; an import elsewhere is a review
error.

### 6.3 Egress

Deny-by-default: `[egress].enabled = false` refuses every external call
with a policy denial and an `egress_denied` event. When enabled:
exact-hostname allowlist match; HTTPS only; redirects are NOT followed
(a redirect off-host is a denial); the resolved address MUST NOT be a
private, loopback, or link-local range unless the host was explicitly
allowlisted for it (SSRF guard); per-tool deadlines and output caps from
the existing gateway apply unchanged. No context content — retrieved
memory, tool output, or model text — can name a host into the allowlist;
it is config plus restart, only.

### 6.4 Confirmation with Disclosure

External confirmations extend Phase 3's argument-hash binding: the
confirmation prompt MUST show the provider, the exact host, and the data
categories that will leave the machine, taken from the registry entry —
not from model output. Approval binds `(tool_id, arguments_hash,
disclosure)`; any change re-gates. All `fire_and_forget` calls confirm
every time; `verifiable` calls follow their registered
`confirmation_policy`. The disclosure shown at confirmation MUST be read
from the durable dispatch record (the `external_calls` row, which exists
before confirmation because the Phase 3 flow dispatches, then parks in
`waiting_for_user`), and `GET /task/{id}` MUST expose it — never
recomputed from model output or transient state.

### 6.5 Ratified Tool List (checkpoint closed 2026-07-16)

The production list is the smallest set supported by Phase 3 usage:

- `web_search(query)` — read-only external search through one configured provider; class
  `verifiable` (the response is its receipt); exact provider host must be egress-allowlisted;
  results pass through the existing 200 KB cap and untrusted observation envelope. The production
  provider is a bearer-protected Cloudflare Worker that holds the Brave API key as a Worker secret,
  returns no more than eight normalized results, and does not cache responses. The direct response
  is the receipt, so one search dispatch performs exactly one provider request. Any provider HTTP
  status of 300 or greater fails the tool. The Worker strips URL query strings and fragments before
  returning results. Queryless public HTTP(S) result URLs are treated as structured public values,
  but path segments of at least 20 characters above 4.2 bits/character are still rejected and known
  Slack/Discord webhook shapes are explicit credential matches. Every other explicit credential
  pattern remains enforced; any result that is actually redacted fails the tool with
  `secret_detected` instead of becoming usable evidence — except that at the final
  observation scan, matched spans are replaced in place with `[REDACTED]` and the
  observation continues; an observation that still matches after replacement, or that
  needed more than the configured maximum of in-place redactions (default 10), fails
  whole, and nothing pre-redaction is ever persisted, returned, or evented (amendment
  ratified 2026-07-19, DECISIONS.md; design in DESIGN_OBSERVATION_TOKEN_REDACTION.md).
- `web_fetch(url)` — read-only external GET; class `verifiable` (the response is its receipt);
  HTTPS and exact-host allowlist only; no redirects; output uses the same cap and untrusted
  observation envelope. It exists to inspect sources returned by `web_search`, not to grant
  arbitrary-host browsing.
- `create_reminder(title, remind_at, notes?)` — external reversible mutation; class `verifiable`;
  `confirmation_policy: "always"`; disclosure includes provider, host, and the title/time/notes
  categories leaving the machine. Dispatch supplies an idempotency key; reconciliation queries the
  provider by stable reminder ID or that key before any retry. Deleting or editing reminders is not
  ratified.

The evidence is five current-information requests (World Cup schedule/result and birthday weather)
and three explicit reminder requests in the durable history. No task or user turn requested email,
messaging, publishing, or a calendar-event mutation. Therefore `send_email`, messaging tools,
`create_calendar_event`, publishing, and every payment/account action are not production tools.

The stable `fire_and_forget` receipt-class contract remains in Part I, exercised through a test-only
MockTransport send fixture in M15. That fixture MUST NOT register in the production registry, appear
in the capability catalog, or receive real credentials/hosts. A future production fire-and-forget
tool requires a new usage record and an explicit §6.5 amendment.

### 6.6 `waiting_for_external_condition`

Activated (it has been schema-reserved since migration 0002). A task
enters it when a `verifiable` action awaits reconciliation that cannot
complete inline (provider processing delay). The worker polls the verify
handler with backoff inside the task's deadline; deadline expiry routes
to the user. Legal transitions:
`waiting_for_tool → waiting_for_external_condition → running | failed |
cancelled | expired`, plus `→ waiting_for_user` for ambiguity routing.

---

## 7. Part II — The Sophistication Ledger

Nothing in this section may be built when Phase 4 opens. Each item
activates only through the procedure in 7.1, keyed on metrics the
Phase 2/3 tooling already produces (`harness.eval.gates`, the golden
report's per-probe `retrieved_memory_ids`, `PHASE3_GATES.md`,
`harness.eval.latency`).

### 7.1 Activation protocol — what to do when a metric arrives

When operations produce a number that crosses an item's trigger:

1. **Record the trigger** in `DECISIONS.md`: the metric value, the exact
   command that produced it, the date, and the threshold crossed. A
   number that cannot be regenerated by a command does not count.
2. **Confirm attribution** using the item's attribution test (each entry
   below defines one). If the metric is explained by a cheaper cause
   (prompt, config, corpus quality), fix that first and re-measure;
   activation requires the attribution test to implicate this item.
3. **Amend this spec**: write the item's normative section (schema/config/
   contracts/milestone with acceptance criteria) into Part I style, in
   this file, as `M17+`. The amendment MUST state the item's **keep
   threshold** (minimum measured improvement) and **removal criterion**.
4. **Build behind before/after evaluation**: measure the trigger metric
   on the same corpus/command immediately before and after the milestone.
   Both numbers go into the gates/`PHASE4_GATES.md` record.
5. **Keep or revert**: improvement below the keep threshold → revert the
   implementation (the spec amendment stays, marked "attempted, reverted,
   evidence"), so the codebase never carries machinery its metric does
   not pay for.
6. **Sunset review**: at every subsequent phase gate, re-run each active
   item's trigger command; if its removal criterion is met, remove it and
   record that too.

### 7.2 Ledger

**A. Cross-encoder reranker** —
*Trigger:* user-corpus golden recall@8 < 90%, or gate-2 irrelevant rate
> 5% suspected to be ranking-caused.
*Attribution test:* from the golden report, compute rank-attribution:
the fraction of missed probes whose target memory appears in the
top-20 candidates but not the top-8. Activation requires ≥ 50% of misses
to be rank-caused; otherwise the deficit belongs to extraction or
embeddings (item D or an embedder swap) — fix there first.
*Judge exclusion (added 2026-07-13):* the retrieval path now ends in a
relevance-judge admission stage (`BUILD_SPEC.md` §6.4). Before computing
rank-attribution, exclude misses where the target was retrieved pre-judge
but rejected by the judge — those are admission-caused and get judge
prompt/schema iteration, not a reranker. Note the golden report currently
records only post-admission injected IDs; the attribution command
requires per-candidate pre-judge ranks, added to the report generator
when this trigger fires.
*Slot:* between RRF fusion and the relevance-judge admission stage (rank
first, then admit); `select_injected` unchanged. *Keep threshold:*
≥ +5 points recall@8 on the same corpus. *Removal criterion:* < 2 points
over the unranked baseline at any sunset review.

**B. Semantic reviewer (second-model decision review)** —
*Trigger:* live decision validity < 95% after one repair, sustained
across ≥ 50 tasks; or a confirmed incident of `asserted`-criteria abuse
gating a side effect in the live record.
*Attribution test:* classify the invalid decisions; activation requires
failures the schema/grammar layer cannot catch (semantically wrong but
schema-valid). Grammar-catchable failures mean prompt/schema iteration
instead.
*Slot:* between decision parse and dispatch, advisory-then-enforcing.
*Keep threshold:* validity ≥ 97% with reviewer on, same task mix.
*Removal criterion:* reviewer overrides < 1% of decisions across a
sunset window.

**C. OpenTelemetry** —
*Trigger:* ≥ 3 debugging incidents recorded in `DECISIONS.md` where the
structured logs and event trail were demonstrably insufficient (each
record names what question the logs could not answer).
*Attribution test:* none — the incident log is the evidence.
*Constraint:* exporters MUST be local-only; off-machine telemetry export
stays on the Section 9 stop lines regardless. *Cost:* dependency
allowlist amendment. *Removal criterion:* no incident consults the
traces for two consecutive sunset reviews.

**D. Specialized extraction model** —
*Trigger:* gate-2 irrelevant rate > 5% after at least two recorded
prompt-iteration cycles with before/after measurements; or user-corpus
recall misses attributed (via item A's test) to extraction quality.
*Attribution test:* re-run the extraction spot corpus live; activation
requires candidate-quality failures (junk proposals, wrong values), not
filter gaps — filter gaps are deterministic fixes in §6.4 of
`BUILD_SPEC.md`. Since 2026-07-13 gate-2 precision is also mediated by
the relevance judge: an irrelevant injection the judge admitted
implicates the judge prompt first; only irrelevance originating in the
stored memory itself (junk value, wrong fact) counts toward this item.
*Slot:* the extract job's model call only; chat stays on the resident
model; scheduling per design §12 (idle-gated, CPU or swapped).
*Keep threshold:* gate-2 rate ≤ 2.5% on the same sampling protocol.
*Removal criterion:* resident-model rate within 1 point of the
specialist at a sunset review.

**E. Prefix-caching refinements** —
*Trigger:* simple-mode p95 > 2× the recorded Phase 3-era baseline in the
gate-5 report, with server-side prefill identified as the growth term.
*Attribution test:* extend `harness.eval.latency` to record
time-to-first-token; activation requires TTFT, not generation length, to
carry the regression.
*Keep threshold:* p95 back within 1.25× baseline. *Removal criterion:*
regression absent after an unrelated model/server change.

**F. Multi-GPU / cloud fallback** —
*Trigger:* gate-5 targets failed on local hardware at real Phase 4
workloads, re-measured after E was considered.
*Constraint:* a cloud path additionally requires the §11 disclosure
machinery (Part I's `external_calls` + opt-in config + redaction before
transmission) applied to the model traffic itself, and its own explicit
user opt-in. *Keep threshold:* gate-5 green. *Removal criterion:* local
hardware change restores gate-5 green.

---

## 8. Milestones and Acceptance Criteria (Part I)

### M13 — Egress + credentials + disclosure schema
Build: migration 0003 (including the `checkpoints` rebuild per §0.1),
`tools/egress.py`, `tools/credentials.py`, the §0.1 registry extensions
(`"always"`, `"external"`, disclosure fields), `[egress]`/`[credentials]`
config.
Done when: with `enabled = false` every external call is denied with
`egress_denied` (deny-by-default proven); exact-host enforcement rejects
subdomains, redirects off-host, and private-range resolutions; a
credential fetched for a tool appears in NO sink (full-store and event
scan in the test); registration of a tool with un-allowlisted hosts
fails; a plan step declaring an `"external"`-level tool is subject to the
§9.1 verifiability rule exactly as a `write_file` step is.

### M14 — Verifiable class + ratified production tools
Build: verify-handler registration, reconciliation flow,
`waiting_for_external_condition` transitions, `web_search`, `web_fetch`, and `create_reminder`.
Done when: a retry never executes before a reconciliation query; crash
at every dispatch/execute/receipt seam reconciles to exactly-once against
a `MockTransport` provider — including through startup reconciliation,
where the Phase 3 fail-and-retry default MUST NOT run for external
receipt classes (§0.1 item 4); reconciliation delay parks the task in
`waiting_for_external_condition` and deadline expiry routes to the user;
search/fetched content arrives as an untrusted, capped observation;
`create_reminder` never executes without confirmation bound to arguments and disclosure, and its
crash matrix reconciles by provider ID/idempotency key before any retry.

### M15 — Fire-and-forget safety class (test-only exemplar)
Build: always-confirm enforcement, send-attempt records, ambiguity
routing, and a test-only MockTransport send fixture. No production fire-and-forget tool is
registered by this milestone.
Done when: the send never executes without a confirmation bound to
arguments AND disclosure (changed body, recipient, or disclosure
re-gates); `max_retries` is structurally 0; crash between send-attempt
record and outcome routes to the user with `external_ambiguity_routed`
and the task NEVER auto-retries; disclosure text shown at confirmation
matches the fixture registry entry, not model output; production registry and capability-catalog
tests prove the fixture is absent.

### M16 — External scenario suite + posture report
Build: scenario tests (unauthorized-host attempts from hostile context,
confirmation bypass attempts, crash-after-send, reconciliation races,
disclosure completeness) + a `PHASE4_GATES.md` report generator in
`harness.eval` recording: unauthorized external calls (must be 0),
duplicate sends (must be 0), confirmation enforcement (must be 100%),
disclosure coverage (every `external_calls` row bound to a confirmation
or read-only class), credential-leak scan (0 hits).
Done when: all scenarios pass offline; the report is green; README
documents keychain setup and the egress allowlist; the Section 7 ledger
has been reviewed against current metrics with the outcome recorded.

Definition of done for Part I: M13–M16 green alongside the entire prior
suite, `ruff check` clean, zero new dependencies, and `PHASE4_GATES.md`
established as the ongoing posture record. Part II has no definition of
done — it is a standing governance procedure.

---

## 9. Stop Lines — MUST NOT Build

- Payment, financial, or account-creation actions of any kind.
- Browser automation; arbitrary code-execution tools; shell egress.
- Autonomous egress outside a task action (no background fetches, no
  telemetry export off-machine, no phone-home of any kind).
- Wildcard or pattern egress allowlists; hot-reloading the allowlist.
- Credential values anywhere outside the gateway's execution scope.
- Any Section 7 item without its recorded trigger, attribution test, and
  spec amendment — including "temporary" experiments on the main branch.
- Multi-agent orchestration; model fine-tuning; memory architecture
  replacement (a framework swap is a Section 7-style evidence decision
  against the golden corpus, not a Phase 4 item).
  Narrow exception ratified 2026-07-26 (DECISIONS.md): **LangGraph as
  the orchestration runtime for the agent iteration only**, per
  `docs/design/DESIGN_LANGGRAPH_ORCHESTRATION.md`. It replaces the bodies of
  `run_iteration` and `_call_tool` and nothing else — memory architecture,
  retrieval, ranking, tools, receipts, provenance, persistence, the worker,
  scheduling, and `recover.reconcile` are outside the exception and remain
  covered by this bullet. It is not a §7 activation and carries no §7 metric
  trigger; the `training/shadow/` run of the same day measured graph structure
  changing 3 of 200 real decision points, and the exception is granted for
  control-flow explicitness, not decision quality. Multi-agent orchestration
  stays stop-lined in full: one agent, at most one active model call, and nodes
  are execution phases, never agents or roles. `LLMProvider` MUST remain the
  model interface — no `BaseChatModel` and no langchain provider package.
  `langgraph` and `langchain_core` are importable only under `harness/agent/`.
  The transitive `langsmith` tracing client MUST NOT be permitted a network
  destination. Before or with the commit that adds the dependency: tracing MUST
  be disabled explicitly in the container environment and in `conftest.py`
  rather than left to its default, and an offline-suite test MUST assert no
  egress outside the configured llama.cpp endpoints — `langsmith` imports
  `requests`, which does not route through `harness/tools/egress.py` and so
  inherits neither the host allowlist nor DNS pinning. The autonomous-egress
  and off-machine-telemetry bullet above is unchanged and governs it.
  Narrow concurrency amendment ratified 2026-07-26 (DECISIONS.md): LangGraph
  migration Phase 4 may schedule the agent iteration's three **existing**
  context inputs concurrently: `retrieve_for_task`, `core.served`, and
  `tasks.recent_observations`. This changes orchestration timing only. It does
  not change retrieval, ranking, admission, trust, token budgeting, context
  order, or any Section 7 item; adds no source or dependency; and is not a §7
  activation. The semantic-memory branch is the only model-bearing branch and
  there MUST be at most one active embed, judge, or generation call. Core and
  recent-observation siblings are read-only SQLite work. All siblings MUST
  settle before the fixed-order context merge and before `select_step` spends
  the step budget. Phase 4 does not authorize the illustrative GitHub or Docs
  sources in the rationale document.
  Narrow read-fan-out amendment ratified 2026-07-27 (DECISIONS.md): the agent
  may issue one `call_tools` decision containing two to four independent calls
  through LangGraph `Send` branches. Eligibility is an explicit registered
  capability (`ToolSpec.parallel_safe`), never inferred from description,
  side-effect naming, or MCP `readOnlyHint`. Confirmation-gated,
  fire-and-forget, locally mutating, generated-ID, memory-distilling, and all
  dynamic MCP tools remain single-flight. Every batch member and disclosure
  MUST be committed before fan-out; every branch MUST settle before receipts
  are committed together in declared order. The task retains one
  `pending_action_id`, pointing to batch member zero, and therefore still has
  only one in-flight dispatch group. Cancellation, restart reconciliation,
  tool-call budgets, gateway admission, egress disclosure, credential scope,
  receipt normalization, and observation trust remain binding per member.
  Source ingestion, when configured, begins only after batch receipt commit
  and runs serially in `batch_seq` order.
  This amendment also permits the existing hybrid retrieval implementation to
  pipeline read-only lexical/vector SQLite work around serial embeddings.
  Embeddings, relevance judging, planning, and decision generation MUST remain
  single-flight; result order remains query declaration order.

If any of these seems necessary to pass a test, the test is being
misread — re-read the milestone before writing code.
