# Decisions

## `partial_result` reports auto-accepted external effects, not confirmed-only (2026-09-23, repair)

**Fault, from live evidence.** `task_c8354b1a` (2026-09-23) created Vikunja
reminder 31 through `create_reminder`, then stopped and reported
`performed_effects []`. `tasks.partial_result` (`harness/store/tasks.py`)
filtered completed actions to `requires_confirmation = 1 AND confirmed_at IS
NOT NULL` — the honest signal when the query was written, but it predates
the 2026-08-27 auto-accept direction (`agent/nodes/dispatch.py:242-247`),
under which most external calls now dispatch with `requires_confirmation =
0` and are disclosed and recorded in `external_calls` instead of confirmed by
a human. The confirmed-only filter silently dropped every such effect.

**Repair.** A completed action now counts as a performed effect if it was
operator-confirmed (`requires_confirmation = 1 AND confirmed_at IS NOT
NULL`) OR has a row in `external_calls` (joined on `action_id`) — either is
evidence something actually happened outside the task. No other
`requires_confirmation = 1` query in the codebase is touched; elsewhere that
column still means operator approval as trust evidence
(`grants/ledger.py`), which this repair does not concern. Proven
red-then-green with cases for an auto-accepted external effect, a confirmed
local mutation, a completed local non-external action, and a failed external
action.

## `_goal_authorizes_write_file` tokenizer fixed for trailing punctuation (2026-09-23, repair)

**Fault.** `_goal_authorizes_write_file` (`harness/agent/plan.py`) matched
`_WRITE_VERBS`/`_FILE_NOUNS` against words tokenized by `_GOAL_WORD`
(`[A-Za-z0-9_.-]+`), which keeps `.` and `-` so a path fragment such as
`notes.txt` can be recognized. The same choice folds a goal's trailing
punctuation into the preceding word, so "Write a file." tokenized to "file."
and never matched `_FILE_NOUNS` — the same fault already repaired for the
reminder gate on 2026-09-22, left unfixed here because the two gates were
not connected at the time.

**Repair.** `_WRITE_VERBS` and `_FILE_NOUNS` now match against an
alphabetic-only token set (`_ALPHA_WORD`, the renamed and now-shared
`_REMINDER_WORD`); `_PATH_HINT` and the goal's stripped-and-lowered form
still read the raw goal, since a path fragment needs `.` and `/` kept.
`_GOAL_WORD` itself is now unused and removed. Proven red-then-green;
the new cases folded into the existing goal-text-gate parametrized test in
`tests/unit/test_policy.py` rather than adding a second function.

## `plan_proposed` and `revise_plan_requested` redact model prose (2026-09-23, augment)

**Gap.** Both events are audit-only and record raw model output verbatim —
`plan_proposed`'s `document` (the raw structured plan) and
`revise_plan_requested`'s `decision` (the raw structured decision) — the one
class of event payload the secret detector never otherwise sees, since every
other event's strings are our own values (ids, hashes), never a model's. A
plan criterion or a decision the model wrote can still recite a secret
verbatim from context.

**Augment, targeted.** Both payloads now pass through
`tools/observation.py:redact_observation` before `record_event`, with a
`"redactions"` key added to the payload when the count is nonzero. Scoped to
exactly these two events — general event redaction is explicitly out of
scope: other payloads carry 64-hex arguments and disclosure hashes that the
secret density detector would mistake for credential material and destroy.
Proven red-then-green: a plan criterion carrying a secret-shaped token
(`AKIAIOSFODNN7EXAMPLE`, the same fixture the secrets tests use) is stored
redacted; the existing F1 test's ordinary evidence path is stored
byte-identical, unaffected.

## `_rewrite_envelope` no longer re-roots an envelope's own output-level siblings (2026-09-23, repair)

**Fault, from live evidence.** `task_c8354b1a` (2026-09-23 15:18Z) proposed the
completion-criterion evidence path `latest.output.status_code` on a
`create_reminder`-only step — the `plan_proposed` event (this file's earlier
2026-09-23 entry) holds the raw document. `_rewrite_envelope`
(`harness/agent/plan.py`, introduced `018979e` 2026-08-17) re-rooted it to
`latest.output.body.status_code`, which never resolves: HTTP's own envelope
(`harness/tools/gateway.py:624`, `output={"status_code": ..., "body": ...}`)
places `status_code` *beside* `body`, not inside it. Every plan revision
re-proposed the same criterion and got the same corruption, until the task
exhausted `max_plan_revisions`. One `decision_refused` event carries this
shape since `018979e` landed — the fault is real but has not been common.

**Repair, not removal or augmentation.** `_rewrite_envelope` re-roots a bare
path onto an envelope marker on the (until now unstated) assumption that
everything under `latest.output` but the marker's own already-lifted receipt
fields belongs inside the marker. That assumption is false for HTTP's
`status_code` and, checked against the same construction, for MCP's
`omitted_content` and `_mcp_tool_error` (`gateway.py:549`) — both are
output-level siblings of `mcp_result`, not fields of it. A new constant,
`_ENVELOPE_SIBLINGS`, names each marker's siblings next to `_ENVELOPE_MARKERS`
with a comment citing the construction site; `_rewrite_envelope` returns a
path naming one of them unchanged, the same way it already leaves a
`RECEIPT_FIELDS` member unchanged. Everything else is exactly `10510c6`:
`reconciliation`/`ok`/`error` still lift to the top level, `latest.output.
results` still re-roots to `latest.output.body.results`, and a path already
written under the marker (`latest.output.body.status_code`) is still left as
written — this repair adds one more thing `_rewrite_envelope` recognizes as
already correct, it does not touch what it corrects.

## `create_reminder` gate widened and its tokenizer fixed (2026-09-22)

**`allowed_tool_ids`'s reminder gate.** `harness/agent/plan.py` offered
`create_reminder` only when the goal matched both `_REMINDER_VERBS` (add,
create, make, schedule, set) and `_REMINDER_NOUNS`. The verb requirement
withheld the tool from goals phrased "Remind me ..." with no verb of their
own — `task_516bf1ca`, `task_1ec6a237`, `task_6f2ed8eb` (2026-08-22/23) all
expired after the planner substituted another tool for the missing one.
`_REMINDER_VERBS` is deleted; the gate now keeps `create_reminder` iff the
goal's words intersect `_REMINDER_NOUNS = {"remind", "reminder",
"reminders"}`.

**Tokenizer fix, same day, found on review.** The gate reused `_GOAL_WORD`
(`[A-Za-z0-9_.-]+`), which keeps `.` and `-` so `_goal_authorizes_write_file`
can recognize a path fragment such as `notes.txt`. Sharing it folded a goal's
trailing punctuation into the word itself, so "Set a reminder." tokenized to
"reminder." and never matched `_REMINDER_NOUNS` — the noun-only gate above
was still silently as narrow as the verb-requiring one it replaced for any
goal ending in a period. The reminder check now tokenizes on `[a-z]+` alone,
a private regex (`_REMINDER_WORD`) that does not touch `_GOAL_WORD` or the
`write_file` gate that shares its flaw and is out of scope here.

**What `create_reminder` being offered actually authorizes — corrected
2026-09-23.** This entry originally claimed an offered `create_reminder`
still parks at confirmation every time. That is wrong: `create_reminder` is
`receipt_class="verifiable"`, not `fire_and_forget`, and
`prepare_dispatch` (`harness/agent/nodes/dispatch.py:242-247`) sets
`requires_confirmation = True` only for `fire_and_forget` sends — "the human
is the only check" because those cannot be verified or retried. Every other
external call, `create_reminder` included, is disclosed before the network,
egress-gated, and reconciled after, so it auto-accepts under the 2026-08-27
operator direction below; no standing Phase 9 grant is needed. The live probe
`task_26e381a3` (2026-09-23) confirmed this the hard way: the 2026-09-22
widened gate offered `create_reminder` to a goal that only asked about
reminders, the model called it, and it created a real Vikunja reminder
unconfirmed. The operator deleted it and directed the narrowing recorded
below.

## `create_reminder` gate narrowed again; F1 envelope repair; F2 audit events (2026-09-23)

**Narrowing, operator follow-up to the 2026-09-22 widening above.**
`task_26e381a3` showed the cost of the noun-only gate: `create_reminder`
auto-accepts (previous entry), so offering it to a goal that only reads or
removes reminders is not a confirmation prompt withheld, it is a mutation
nobody asked for. `allowed_tool_ids` now offers `create_reminder` iff
`"remind"` is one of the goal's words, or the goal's words intersect both
`_REMINDER_NOUNS = {"reminder", "reminders"}` and a new `_REMINDER_VERBS =
{"set", "add", "create", "make", "schedule", "put"}`. "Remind me ..." still
needs no verb of its own — the 2026-08-22/23 tasks the widening fixed are
still fixed — but "What reminders do I have?" and "Delete my reminder." no
longer clear the gate.

**F1: `_rewrite_envelope` re-rooted a dead path onto another dead one.**
`task_26e381a3`'s plan held the evidence path
`latest.output.body.reconciliation.body.remind_at`. `_rewrite_envelope`
(`harness/agent/plan.py`) stripped the `body` envelope marker and re-rooted
the remainder onto the tool's envelope root, but `reconciliation` was
promoted to a top-level receipt field by the 2026-08-09 decision — it was
never under `output` in the first place, in any envelope. The repair
re-rooted it onto `body` a second time, which is exactly as dead as the path
it replaced. Contributing but out of scope here: `MAX_OFFERED_TOOL_PATHS=8`
never surfaces a `latest.reconciliation.*` example to the planner for
`create_reminder`, so the model has no worked example to imitate; left
unchanged. `_rewrite_envelope` now checks for a bare `RECEIPT_FIELDS` member
(`reconciliation` above all) before treating anything as envelope-relative,
and re-roots it straight onto `latest.<field>`.

**F2: audit-only events, `revise_plan_requested` and `plan_proposed`.** The
fault this is meant to surface: a `revise_plan` decision on a step that is
already mechanically complete carries no reason to the planner, so an
identical plan is re-proposed, `P5_REVISION_CHANGES_NOTHING` fires twice, and
the task parks. The cause — why the model asks to revise complete work — is
not yet known; these events exist to learn it before any behavioral fix is
attempted. `dispatch_decision` (`harness/agent/nodes/decision.py`) records
`revise_plan_requested` with the target step id, the model's decision
verbatim, and `active_step_ready` (already computed by `prepare_decision`
that iteration, so recording it costs no new evaluation). `plan.produce`
(`harness/agent/plan.py`) records `plan_proposed` with the attempt number,
whether it is a revision, and the raw structured-output document, written
immediately after `chat_structured` returns and before
`validate_plan_document` or any normalization touches it — so the F1 class of
fault has pre-repair evidence to read instead of only its outcome. Both event
types are audit-only: neither is named in any prompt/context-assembly,
recovery, or event-type-filtered query (`harness/store/actions.py`'s
plan-scoped feedback query, `decision.py`'s `loop_detected` read, and
`cli/jobs.py`'s failure-type read were the only type-filtered consumers
found, and none names either type). Event payloads carry no redaction: no
redaction path exists at the event-write layer today (`harness/store/
events.py:append` writes the payload as given); this matches how
`plan_rejected` and `revise_plan`'s own decision payload were already
written, so it is a pre-existing property of the events table, not a new
gap opened here.

**Built and removed the same day: `P3_UNBACKED_EFFECT_CLAIM`.** A plan rule
(`unbacked_effect_claims`) rejecting a step whose criteria claim a completed
mutation — "a tweet ... is posted", "the reminder is created" — while none
of its declared tools can perform one, evidenced by the 2026-09-22 vLLM
thinking-mode measurement (78 plans, `build_history/operations/
VLLM_REVERT_AUTOROUND_DFLASH2_2026-09-22.md`), which found the non-thinking
planner writing exactly this shape and `validate_plan` accepting all of it.
Removed on operator decision, reviewer-identified and lead-verified:
`_compact_terminal_assertions` (`harness/agent/plan.py:277-318`) deliberately
preserves a lone asserted no-tool step and a terminal report after completed
revision steps, so an honest report — "Explain how an email is sent over
SMTP", "Report that the reminder was created" (describing a mutation a prior
step's receipt already backs) — would be rejected by the same word match as
the fabrication it was built to catch. A word match cannot tell the two
apart. `harness/agent/plan_rules.py` is back to byte-identical with the
commit before this rule existed; `tests/unit/test_plan_rules.py` (which held
only this rule's tests) is deleted. **The fabrication gap the measurement
found is still open** — unobserved in production so far, but nothing in the
harness catches it; a repair needs a check that can distinguish a backed
report from an invented one, which a closed word list cannot.

## Three context-size optimizations for chat and agent turns (2026-08-31)

Operator direction ("Do all three"), deployed live together in commit
`1859c40`.

**Scoped capability catalog for decision calls.** `agent/nodes/decision.py`
now computes the set of tool IDs named in the active plan's steps and, when
that set is non-empty, passes `scope=plan_tools` to `capability_catalog` and
`unlisted_capability_ids` to `assemble_agent_context`. Tools outside the
scoped set are not omitted — they render as a names-only
`[AGENT CAPABILITY CATALOG names_only=true]` block, so identity is still
reachable without paying full-catalog cost. An empty `plan_tools` set
preserves the full catalog, keeping the 2026-07-15 amendment intact for that
case. Measured: a Plan agent's full catalog was 3668 tok; a scoped catalog
for a typical 3-tool step is ~270 tok. This is the one of the three that
required a spec amendment — see BUILD_SPEC_PHASE3.md §6.2.

**`grep_files` and `file_info` removed from `CHAT_TOOLS`.** `router/rules.py`
`CHAT_TOOLS` drops from 9 to 7 entries. Both tools had one lifetime call each
and cost 393 tok/turn in the chat system message. Neither is lost: chat can
still reach them via task dispatch.

**`OWN_TASKS_CLAUSE` moved out of the system message.** `chat/turn.py` no
longer appends `OWN_TASKS_CLAUSE` into message 0. Instead it passes
`task_guidance=OWN_TASKS_CLAUSE` to `assemble()`, which renders it as a
`[TASK GUIDANCE trust=system]` block among the per-turn `context_parts`. This
keeps the system message stable across a session's first `start_task`, so
that call no longer invalidates the entire prefix cache.

Measured post-deploy: simple chat warm 0.73-0.80s (was 1.5s, ~50%
improvement), simple chat cold 2.23s, with retrieval ~3.1s (was 3.4s).

## External tool actions auto-accept; `confirmation_policy="always"` now means disclosed-and-verified, not prompted (2026-08-27)

Operator direction, executed via the M17 amendment pattern. Every external
tool whose `receipt_class` is not `fire_and_forget` — the ones the gateway
already discloses before the network call, egress-gates, and reconciles
against provider evidence afterward — no longer stops the task on
`waiting_for_user` for an operator confirmation. `fire_and_forget` sends are
unaffected: they cannot be verified or retried after the fact, so the human
remains the only check. File-mutation overwrite confirmation is unaffected —
that decision was never keyed on `confirmation_policy`.

`confirmation_policy == "always"` keeps its name and its disclosure/
verification meaning; only `dispatch.py`'s prompting decision changed, from
gating on the spec's policy to gating on `receipt_class`
(`harness/agent/nodes/dispatch.py:242`). The gateway's own authorization
followed: both the admission check (`tools/gateway.py`, `_admit`) and
`verify_action` now read the durable action row —
`action.requires_confirmation and action.confirmed_at is None` — instead of
re-deriving the answer from `spec.confirmation_policy` at authorization time.
That row was already the transaction-committed authority
(`store/actions.py:519-524` resolves a standing grant into
`requires_confirmation` at dispatch), so the second, policy-keyed check this
replaces was redundant with it, and `ToolGateway._grant_backed` — the method
that existed only to let that redundant check see past a grant — is deleted
as dead code.

Consequence: Phase 9 grant evidence stops accruing from external-tool
confirmations, since there is no longer a confirmation for a grant to stand
in for. The trust ledger still applies to file-mutation overwrite
confirmations, which this change does not touch.

Recorded under the Part A refactoring pass (item A9). `harness/reflection/
posture.py` imports from `harness/eval/reflection_gates.py`, which reads as a
production-code dependency on the test-facing `eval` package. It is left in
place rather than moved: `reflection_gates.py` is a Phase 12 gate generator,
its placement under `harness/eval/` is spec-governed, and duplicating its
logic into `harness/reflection/` to avoid the import would create the second
implementation the project's debugging conventions forbid. The exception is
narrow and named here so a future layering sweep does not "fix" it by
moving or duplicating the module.

## The three empty eval placeholder directories are deleted (2026-08-23)

`tests/evals/memory/`, `tests/evals/routing/`, and `tests/evals/adversarial/`
held nothing but an empty `__init__.py` each; the dimensions they stood for
are now covered by JSONL case files under `tests/evals/cases/` per the
15-dimension eval suite (Part E). Deleting them removes dead scaffolding, not
coverage — the case files already carry the load. Part of the Part A/E
refactoring pass.

## `harness/chat/` replaces the chat pipeline inside `api/routers/chat.py` (2026-08-23)

Item A5 of the refactoring pass. The chat-turn pipeline — retrieval,
`assemble_messages`, the structured control call, tool rounds, the final
call, and the atomic turn commit — moved out of `harness/api/routers/chat.py`
into a new top-level `harness/chat/` package, with `TurnDeps` mirroring the
existing `IterationDeps` shape from `harness/agent/`. This resolves a layering
inversion that had stood since Phase 3: the model-facing turn loop lived
inside the HTTP layer rather than beside the other model-facing loop
(`agent/loop.py`). Nothing under `harness/chat/` imports from `harness/api/`;
the router now calls into `harness/chat/` the way `api/routers/tasks.py`
calls into `harness/agent/`. No behavior change — the turn contract, the
2 s retrieval deadline, and the one-tool-round ceiling are unchanged, only
relocated.

## `resolve_workspace_path` moves to `tools/paths.py`; the confinement site stays single (2026-08-23)

Item A4 of the refactoring pass. `resolve_workspace_path` moved from
`harness/tools/gateway.py` to a new `harness/tools/paths.py`. This is the
confinement site BUILD_SPEC_PHASE13 §6.2 names as the one place tool paths
are resolved inside the workspace root and checked against protected
mutation — that requirement binds the function, not its file. Every caller
was updated to import from the new location; no second resolution path was
added anywhere, so the site is still singular, only its address changed.

## Store facade split: `task_rows.py` extracted, `store/tasks.py` re-exports (2026-08-23)

Item A2 of the refactoring pass. `harness/store/tasks.py` had grown large
enough to hold both the task row primitives and the higher-level
transitions that depend on `store/actions.py` and `store/plans.py`, which
made `tasks` ↔ `actions` ↔ `plans` a real import cycle rather than a layered
dependency. The row-level primitives moved to a new `store/task_rows.py`;
`store/tasks.py` now re-exports the public API from it plus its own
higher-level functions, so every existing `from harness.store.tasks import
...` call site is unchanged. `actions.py` and `plans.py` now depend on
`task_rows.py` instead of `tasks.py`, which turns the cycle into a DAG.
No public function signature or behavior changed — this is a decomposition
of one oversized module, not a redesign.

## `prepare_dispatch` LangGraph wiring missing a `"fail"` route (2026-08-22)

Step 5 of the Phase 13 §8.1 ceremony (Nous editing its own repository, via
`project_4c340dc1`) hit a `KeyError: 'fail'` in `harness/agent/graph.py:1769`.
`_project_preconditions` returns `{"route": "fail"}` when a project snapshot
fails, but the `prepare_dispatch` node's edge map only mapped `"deny"` and
`"ok"` to their next nodes — LangGraph's edge lookup is an unguarded dict
index, so the unmapped `"fail"` route raised instead of sending the task to
`fail_task`. Fixed by adding `"fail": "fail_task"` to the edge map. Full
ceremony record in
`build_history/phase13/verification/CEREMONY_8_1_2026-08-22.md`.

## `P5_REVISION_CHANGES_NOTHING` trap fixed (2026-08-22)

The trap filed as "Bug 3 — found, not fixed" during the §8.1 ceremony setup
(`harness/agent/plan.py:581-593`, `store/plans.py:251-262`) is now fixed.
The recovery text at that point told the model to "return `complete_step`,"
a move the plan schema at that recovery point cannot express, and
`step_shape` in `store/plans.py` compared criteria order-sensitively, so a
revision that only reordered criteria counted as a "new" step and the model
could loop without ever satisfying the recovery instruction.

1. `store/plans.py:step_shape` now compares criteria order-insensitively, so
   a reordering-only revision is recognized as unchanged rather than new.
2. `harness/agent/plan.py`'s recovery text no longer instructs the
   unreachable `complete_step` return; it now names an action the schema at
   that point can actually express.

Found and fixed during Phase 13 §8.1 ceremony step 5 (Nous self-edit). Full
ceremony record in
`build_history/phase13/verification/CEREMONY_8_1_2026-08-22.md`.

## Project-task write path deadlocked and crashed on every call; both fixed for the §8.1 ceremony (2026-08-22)

Live-running the Phase 13 §8.1 ceremony for the first time (a real
`edit_file` against a registered scratch project, `project_e8708d78`) found
two independent bugs that blocked every project-task tool call, in order of
which one a call hit first.

1. **Self-deadlock in `harness/store/code_projects.py`.** Five read-only
   functions called `transaction(database)`, which issues `BEGIN
   IMMEDIATE`. `actions._dispatch` calls them from inside a write
   transaction it has already opened, so the second `BEGIN IMMEDIATE`
   blocked on a lock the same call stack was holding, and every
   `edit_file`/`write_file` call died after the 5s lock timeout with no
   file ever touched. Fixed by changing the five functions to
   `closing(database.connect())` for reads instead of opening a second
   write transaction — they only read, so no transaction was needed at all.
2. **`PurePosixPath.full_match()` in `harness/tools/gateway.py:253`.**
   `full_match()` is a Python 3.13 `pathlib` API; the container runs Python
   3.12.13, so every `edit_file` call raised `AttributeError` before the
   deadlock in (1) could even be reached on a fresh call. Fixed by
   replacing the call with regex-based glob matching equivalent to the
   intended match semantics.

Both were on the tool-call path exercised by every project-task write, not
specific to the ceremony's calculator example, so any Phase 13 write task
before this fix would have failed the same way. A third bug —
`P5_REVISION_CHANGES_NOTHING` in `harness/agent/plan.py:581-593`, where the
recovery text tells the model to return `complete_step` but the plan schema
at that point cannot express it, compounded by `step_shape` in
`store/plans.py:251-262` comparing criteria order-sensitively — was found
during the same session and left unfixed; it did not block the ceremony
task, which never revised its plan. Full ceremony record, including the
successful run and the context-budget observations made alongside it, in
`build_history/phase13/verification/CEREMONY_8_1_2026-08-22.md`.

## Extraction guidance rewritten to stop dropping stated personal facts (2026-08-21)

A 22-turn stress test produced 117 memories from web search results
(`external_document`) and 1 from chat turns (`user_statement`). Three
independent failure modes, all in `harness/memory/extraction.py`:

1. `EXTRACTION_GUIDANCE`'s closing hedge — "When in doubt, return
   `{"memories": []}`. An empty result is correct for most turns." — was
   over-applied by the local model (Qwen 3.5 27B) to short, ordinary user
   statements. Replaced with a positive statement of what counts as a durable
   fact, a question rule making the question mark decide the *label* rather
   than whether to extract, three worked examples, and a closing rule naming
   exactly which turns are correctly empty (only greet/thanks/acknowledge/
   pure-request) instead of inviting doubt to drop everything.
2. `_span_sentence_is_question` scanned forward from the span to the first
   terminator, so "I'm vegetarian — will that be hard in Japan?" with span
   "I'm vegetarian" reached the trailing `?` and classified a correctly
   extracted statement clause as interrogative, dropping it as
   `rejected_interrogative`. Not changed by this fix — `EXTRACTION_GUIDANCE`
   now tells the model to label such spans `presupposition`/`inferred` up
   front, which is exempt from the interrogative rejection by design.
3. `memories.write_candidate` can return `status == "duplicate"`, which
   matched none of the four branches in `extract_user_interaction`
   (`written`/`superseded`/`conflicts`/`rejected_tombstone`). A correctly
   re-extracted fact reported `written=0` with every counter at zero,
   indistinguishable from the model returning nothing. Added a fifth branch
   and a `duplicates` counter.

Also added: `ExtractionResult.candidates` and `.duplicates`, an
`extraction_completed` event emitted once per call to
`extract_user_interaction` (including the smalltalk-skip early return) via a
new `_extraction_event` helper, so the diagnosis above is provable from the
events table rather than inferred from an absence of memory rows. The payload
is integers plus the `source_kind` enum only — never a span, value, or
subject_key.

`EXTRACTION_PROMPT` stays byte-identical; only `EXTRACTION_GUIDANCE`'s body
changed. `VALIDITY_GUIDANCE` and `PARTITION_GUIDANCE` are untouched. Still
exactly one `chat_structured` call per non-smalltalk interaction; all six
post-processing rejections stay in place and in order.

`handle_extract` still discards the `ExtractionResult` return value — the
event is now the durable record, so that is no longer a gap.

The live acceptance gate (`tests/live/test_extraction_probes.py`, six turns:
the four observed misses, one multi-clause, one negative control) has not
been run in this session — it needs the running model server and is the
red-before-green baseline plus the post-fix confirmation, both owed before
this fix is considered verified end to end. Offline: full suite, ruff check,
ruff format — all green.

## Phase 12 reflection switched on, thresholds still provisional (2026-08-21)

`[reflection].enabled` moves false → true by operator direction, the same day
the phase landed dormant under the entry-gate waiver recorded below.

**The thresholds are unconfirmed.** `posture_cadence_days = 7`,
`draft_max_bytes = 65536`, and `max_open_drafts = 5` are the spec's provisional
placeholders, carried into `config.toml` unchanged. The waiver below declares
the confirm-or-replace re-ratification owed *before* the switch is set true;
the operator has instead set it true first and deferred that duty to before the
first watch row is registered. This entry is the record of that ordering, not a
claim the duty is discharged. Until it is, no watch exists for a threshold to
govern, so nothing runs against an unconfirmed number.

**What true means.** The machinery is registered and answers; it does not act.
The database holds zero watch rows and zero drafts, so the phase evaluates
nothing and drafts nothing today. Registering the first watch is the next
operator act, and it is gated on the confirm-or-replace above.

**What is unchanged.** Phase 12 amends zero stop lines, so nothing forbidden
yesterday is permitted now. A drafted memo remains inert prose in the agent
workspace that only the operator moves out, by hand. The clerical-burden log
started 2026-08-21 keeps running and its ≥ 30-day window still closes
2026-09-20; if it closes on a trivial burden that is evidence against the phase
and is to be recorded as such.

**This is not a Phase 4 §7 activation.** The Part II sophistication ledger is
untouched in authority. Every crossing still requires the full §7.1 protocol,
human-executed, before any code.

## Phase 12 entry gate waived; reflective governance is built dormant (2026-08-21)

The operator directed Phase 12 to be implemented and the §0 entry gate bypassed.
`BUILD_SPEC_PHASE12.md` §0 reserves exactly this move to "a future recorded
operator decision"; this entry is that record, and it is M46's re-ratification.
The spec's STATUS block is left as written — the waiver lives here, not in the
spec. The direction is a governance decision, not a claim that the gate passed.

**Item by item.**

1. *Prior suite and posture reports green; `RISKS.md` reviewed.* **Met.** The
   suite is green and the three rows this entry adds are the review.
2. *Clerical burden measured over the prior ≥ 30 days, with at least one real
   instance of a trigger or review noticed late.* **Not met.**
   `build_history/phase12/planning/CLERICAL_BURDEN_LOG.md` started its clock on
   2026-08-21 — the same day as this waiver — so the window cannot close before
   2026-09-20 and holds zero rows today. There is no priced burden and no
   recorded late notice.
3. *At least one Phase 4 §7 trigger has genuinely fired.* **Not met.** No §7
   trigger has fired in the project's history, ever. The weaker claim the gate
   permits in its place is the honest one: the pipeline is being built against a
   predicted burden rather than an observed crossing.
4. *M46 governance record complete; operator re-ratification.* This entry, the
   three `RISKS.md` rows, the `CLAUDE.md` posture amendment, and
   `build_history/phase12/planning/PHASE12_ENTRY_EVIDENCE.md`.

Items 2 and 3 are waived. Neither is marked satisfied anywhere.

**What bounds the risk, since the gate does not.** Phase 12 amends **zero** stop
lines — §0.2 is empty by design, and the spec says outright that a milestone
appearing to need one is misdesigned. So no existing behavior changes: nothing
that was forbidden yesterday is permitted today, and the phase must be buildable
entirely inside authority the system already has or it is the wrong phase. Model
text still becomes nothing. A drafted memo is inert prose in the agent
workspace; only the operator moves content out of it, by hand, outside the
harness. Metric computation stays infrastructure — the model narrates numbers
the generators hand it (§0.3) and never computes or adjusts one. The landing is
dormant: `[reflection].enabled = false` and zero shipped watch rows, so
enabling the feature and creating the first watch remain two further operator
acts.

**The clerical-burden log keeps running.** The measurement does not stop because
the gate was waived; the log is the thing that will later say whether the phase
was worth building, and it can only say so if it is still being filled in. If
the ≥ 30-day window closes on a trivial burden, that is evidence against the
phase and must be recorded as such rather than explained away.

**This is not a Phase 4 §7 activation.** The Part II sophistication ledger is
untouched in authority. Phase 12 makes it *watched* — machine evaluation and
late-notice protection on recorded triggers — and every crossing still requires
the full §7.1 protocol, human-executed, before any code. The §7 ledger itself is
not edited by this entry.

**Still owed.** Every numeric threshold in `BUILD_SPEC_PHASE12.md` remains a
provisional placeholder. The confirm-or-replace re-ratification against real
clerical-burden evidence is owed before `[reflection].enabled` is ever set true,
in the same shape as the 2026-07-24 Phase 8 waiver's re-validation duty.

**The declined alternative** remains the current state: the operator doing all
clerical governance by hand, forever. It is fully workable and the available
evidence favors it, since the burden it costs has not yet been priced. The
operator knowingly chose to build the closed, dormant machinery now.

## The transition table is completed rather than bypassed (2026-08-19)

A refactoring pass over the store found that `LEGAL_TRANSITIONS` in
`store/tasks.py` — named in `CLAUDE.md` as the owner of the legal-transition
invariant — was not the only answer to whether a transition was legal, and was
not the answer that won. `force_expire`, `park_for_reconciliation`, and
`route_external_ambiguity` each performed their status change in hand-written
SQL that never consulted it, so three transitions ran for the life of Phase 4
without being declared anywhere.

The conflict is inside §6.1 rather than between the spec and the code. Its
prose expires "any non-terminal task"; its table gives `queued` and `planning`
no `expired` exit. The table also predates `waiting_for_external_condition`
entirely, so it never grew the §6.6 edges.

Two readings were put to the operator. **Reading A**: the prose is the
maintained half, so widen the table to describe what the system does.
**Reading B**: the table is authoritative, so narrow the callers — routing
ambiguity through `waiting_for_external_condition` in two hops, which is legal
at both, and finding some other exit for a stale queued task.

Reading B fails on expiry. `queued` permits only `planning` and `cancelled`,
so expiring a task that never started would have to record it as cancelled —
which says the operator stopped it rather than the deadline catching it, and
discards the §6.1 requirement that expiry carry a partial result. Reading A
was taken; Phase 4 §0.3 records the amendment.

Two claims made while analyzing this were wrong and are corrected here, since
both were used as arguments. Expiry from `queued` was described as latent: it
is reachable by design, because startup reconciliation walks every non-terminal
task with no status filter. And `running` was described as an unreachable
source for the reconciliation park: it is the *primary* source, because
`confirm_action` leaves the task `running` with its action still `pending`, and
only always-confirmed tools are verified at all. The integration suite caught
the second one when the guard was narrowed on the strength of it.

The bypass parameter added to carry the three exemptions is gone with them, so
the table is the whole answer again. `confirm_action` was a fifth site
hand-rolling a transition the table already permitted, and now shares the same
path. The property test in `tests/store/test_task_properties.py` that had to
wave `expired` past its own edge check no longer does, which is the practical
evidence that the table now covers every edge the system performs.

## Retrieval stops letting ingested pages outrank what the operator said (2026-08-18)

Peter reported that Nous was not storing what he told it to remember. It was:
`preference.assistant_name = "Autonomous Memory & Operations System (AMOS)"`
was written 11 seconds before a session asked "What is your name?" and got
"I don't have a personal name." Extraction had 259 done jobs and zero dead
ones. Nothing was lost on the write path; three things went wrong on the read
path, and this entry ratifies the three fixes. Executed as the M17 pattern:
`BUILD_SPEC.md` §6.3 carries the normative text as one amendment covering
steps 5 and 6, and this entry is the ratification.

**This is the Phase 7 §7 "quiet corpus skew" risk row coming due**, not a new
finding. That row predicted low-value external memories would crowd out
confirmed human facts and named the revisit condition: external memories
exceeding a recorded share of injections without recall benefit. Measured on
the live database 2026-08-18: 249 of 352 active memories (71%) are
`external_document` — article bylines, restaurant write-ups, job postings —
against 57 the operator himself stated.

**What failed, in the order it failed.**

1. *The trust tier was decorative.* `_sort_rankings` applied source trust as a
   tie-break **below** the fused score, and RRF scores are `1/(rrf_k + rank)`:
   with `rrf_k = 60`, the entire k=20 ranking spans a ratio of 61/80, so two
   rows essentially never tie and the tie-break essentially never fired. Phase
   7 §6 says retrieval ordering sees the tier. It did not.
2. *`max_injected = 8` is a hard cut with no floor for human facts.* The
   correct memory ranked 10th of 13 lexical matches for "name" and was cut.
3. *The judge could not admit a fact about Nous itself.* `RELEVANCE_PROMPT`
   scoped recall to "about me, my people, preferences, history, or plans". A
   question about the assistant is none of those, so `preference.assistant_name`
   was rejected however well it ranked. Isolated, same four candidates:
   "What is your name?" → `[]`; "what did I name you?" → the name.

**The three fixes.**

1. **Trust multiplies the fused score.** `score(m) = weight(source_type) ·
   Σ 1/(rrf_k + rank_i(m))`, weights 1.0 / 0.85 / 0.55 / 0.45 / 0.35 down the
   Phase 7 §6 hierarchy, equal within a tier. 0.55 is chosen so an external row
   must appear in **both** arms to outrank a single-arm human fact —
   corroboration, which is the operational reading of "observed, not
   confirmed". Ordering within a tier is untouched, so a single-source corpus
   ranks exactly as before; the offline golden set holds at recall 1.0.
2. **`[memory].max_injected_external` (default 3)** bounds how many of the 8
   slots ingested rows may hold. Selection is now two passes: the first defers
   external rows over the cap, the second offers exactly those back for slots
   the first left empty. It bounds crowd-out and never recall — a question
   whose only answers are ingested documents still fills all 8 with them, and
   that property is what the second test asserts. `null` restores the
   single-pass behavior byte-for-byte.
3. **The judge prompt admits facts about the assistant** — its name, how the
   user addresses it, its persona, a standing instruction — as personal recall,
   because the user chose those facts and stored them. This is prompt text, not
   spec-verbatim text: §6.2's verbatim rule governs the system prompt, and the
   relevance prompt has never been pinned in a spec.

**Evidence.** A 10-probe recall harness run against a copy of the live
database, real model and real embeddings, questions whose answers are stored:
**7/10 before, 9/10 after**, and every one of the three recovered probes had
been lost in fusion rather than in storage. Full suite 895 passed, slow gate
24 passed, golden-set recall floor 1.0 unmoved.

**The tenth probe is a different thing, and was deliberately not fixed.**
"What's my home address?" still returns nothing, because
`profile.home_address` is `sensitivity = "sensitive"` and §6.3 step 3 admits
sensitive rows only when the query names a deterministically recognized
sensitive topic — which `contains_sensitive_topic` does not do for "home
address". Open the gate and the row ranks first, so this is policy working as
specified, not ranking. Whether a home address should be `sensitive` at all,
and whether the topic recognizer should cover it, is a separate decision and
is left to the operator.

**Also observed, not fixed here.** The same statement produced two rows 11
seconds apart under drifting subject keys — `assistant.name` and
`preference.assistant_name` — and supersession matches on exact `subject_key`,
so both stay active and each consumes an injection slot. Key-drift dedup is a
real defect with a real cost, and it is a change to the write path rather than
the read path; it is recorded here rather than folded into a retrieval
amendment.

## The engineering capability is switched on, with zero projects behind it (2026-08-18)

Operator direction, taken immediately after M54's offline half landed. Phase
13's master switch moves `[code].enabled = false → true` in `config.toml` on
peter-sys, where the file is bind-mounted, so the change takes effect on
restart and reverses the same way.

**What the switch actually does, and what it does not.** It registers
`edit_file` and `run_command` in the builtin registry
(`harness/tools/builtin.py:592`), makes the `/code/*` operator routes answer
instead of returning 409, adds a `code` block to `/health` reporting whether a
sandbox can be created, and lets `POST /task` carry an operator-supplied
`project_id`. It does not give any task a place to work: the database still has
zero `code_projects` rows, and `plan.allowed_tool_ids` (`harness/agent/plan.py:207`)
strips both project-only tools from a task with no `project_id`. Registering a
root and enabling it are two further operator acts, deliberately separate, and
the ratification that clears the per-edit confirmation park is the registration
— not this switch. A chat turn is unaffected either way: `CHAT_TOOLS` never held
these, and §9 forbids them there.

**Why now rather than after the ceremony.** The order is forced. §8.1 requires
a scratch project, a task bound to it, and confirmation from `events` and the
receipts that `edit_file` and `run_command` ran — none of which can happen while
the routes return 409. The ceremony is the gate; the switch is its precondition.
`docs/gates/PHASE13_GATES.md` therefore still records **OFFLINE PASS, LIVE
CEREMONY OWED**, and enabling does not advance that verdict by itself.

**The four questions, answered before the flip.** *What can the system now do
that it could not?* Nothing yet, beyond an operator reaching `/code/*`; with a
project registered and enabled, a task bound to it can edit files inside that
root and run one shell command at a time inside a `bwrap` sandbox with no
network namespace. *What must never happen?* Nothing resolves outside the
registered root; `docs/specs/**`, `DECISIONS.md`, `config.toml`, `.git`, and the
database files stay readable and unwritable; no command reaches the network; no
model-facing path creates, enables, or reconfigures a project; nothing
auto-merges, pushes, reverts, or deploys. *Which tests prove those boundaries?*
`tests/security/test_code_confinement.py`, `test_code_sandbox.py`,
`test_capability_escalation.py`'s M54 extension, and
`tests/integration/test_code_snapshot.py` — 121 functions in the security
directory, 0 escapes, measured in `PHASE13_GATES.md`. *How does it recover
halfway through?* A project task branches before its first mutation or fails
outright; a crash mid-command leaves a reconcilable action that settles `failed`
and is never re-run, with branch and snapshot intact; `nous code revert` is
operator-invoked and restores the base commit.

**The residual risk is unchanged and stated rather than mitigated.** `RISKS.md`
row 1 (three container relaxations, live since the 2026-08-17 deploy) and row 2
(the system can edit the tests that prove its own boundaries) both stand. Row 2
is why a suite run reported by a Nous task is not evidence and why §8.1 step 5
makes the operator's own run, from the deployment tree, against the merge, the
thing that counts. Reversal is one line and a restart: no schema migration, no
data written, and disabling with a project registered denies its tasks rather
than relocating their writes (`gateway.path_policy` raises `ProjectDisabledError`).

## A marker is formatting on both surfaces, and a reply is spoken while it is still being synthesized (2026-08-18)

Operator direction, from two defects reported together against the mobile
interface: the voice started long after the text appeared, and the model's
markdown was reaching both surfaces as literal punctuation — read aloud as
"asterisk", printed on screen as `**`. They turn out to be one cause and one
mismeasurement, so they are recorded together.

**The delay was request size, not the engine.** Kokoro runs at a real-time
factor near 0.26, and `/voice/speak` was called once with the whole reply, so
the wait before the first word was linear in the length of the *answer*.
Measured on the deployed engine: **7.55 s** before any audio for a
429-character reply, against 28.2 s of speech. The reply is now cut at sentence
boundaries and spoken as a pipeline — the first chunk small and synthesized
alone, every later chunk synthesized under cover of the previous one's playback
— which puts the first word at **2.49 s**, three times sooner, and makes the
wait a function of the first sentence rather than of the whole answer. Synthesis
outruns playback about four to one, so one chunk of lookahead keeps the speaker
fed: 6.13 s of synthesis hid under 29.2 s of playback in the same measurement.
Chunk targets grow (90 characters, then ×2.5, capped at 400) because only the
first one is exposed; larger later chunks mean fewer requests and longer runs
for the engine's prosody. A reply shorter than the first target is still one
request, byte for byte what it was.

**What chunking is not.** It is not the token streaming §9 forbids and it is
not a second transport. The reply text arrived once, in a single terminal frame,
after the turn commit, before any narration begins — this is playback of text
the client already holds, over repeated calls to the one route that already
existed. `BUILD_SPEC_MOBILE.md` §6.5 states the bound; no stop line is amended,
and §0.2 still names seven and only seven.

**A marker is not a word, so the engine never sees one.** Normalization landed
server-side in `harness/speech_text.py`, called by `/voice/speak` (§5.4, MUST):
emphasis, headings, bullets, fences, code spans, link syntax, and table
scaffolding are removed, and nothing else is. Server-side rather than in the
app for two reasons — every caller and every chunk of one reply then hear the
same text, and a chunk boundary can split a marker pair, which a per-chunk
client stripper would hand straight to the speaker. It is not truncation: no
word, number, or identifier is dropped, `max_tool_rounds` becomes three spoken
words rather than losing its underscores, and the §5.4 cap is still read
against the body the client sent, before normalization, so shrinking text can
never admit an oversize one. Text that is *only* markers is refused with 422
rather than sent on as an empty synthesis request; the launch probe's own
`{text: ""}` still earns the 422 it already expected. `voice_synthesized
{chars}` now counts what was spoken, which is what the engine was given, and
§9's event vocabulary is unchanged.

**The screen half is an amendment to §6.4, and a narrow one.** Assistant chat
text now draws inline emphasis — bold, italic, strikethrough — instead of
printing its markers. Asked whether to render emphasis, strip the markers flat,
or fix speech only, the operator chose to render. The scope is emphasis and
nothing else: links, headings, lists, code blocks, and tables keep every marker
they came with; nothing rendered becomes interactive, so §9's line on the app
never interpreting content, only rendering it, holds — this changes glyph weight;
an unmatched marker stays visible, because it was never emphasis and closing it
would reflow a sentence around a decision the model did not make; the human's
own turns are shown back exactly as typed or transcribed, which is the same
reason the conversation overlay shows a transcript verbatim (§6.5a); and
untrusted content — task observations, fetched text, everything in `Disclosure`
— is not touched, so §6.4's first bullet stands unamended. This is a §6.4
rendering rule, not a §9 stop line, so it is an ordinary spec edit: §0.2's
exhaustive list of seven does not gain an eighth item.

**Both codebases.** Harness: `harness/speech_text.py`, the `/voice/speak`
normalization, and tests at both layers. App: `src/voice/narration.ts`
(chunking and the pipeline), `src/text/emphasis.ts` and
`src/components/Emphasized.tsx` (the rendering), wired into the conversation
loop, the per-message Listen control, and the overlay. Stop now aborts a
narration as well as silencing the speaker — `stopPlayback()` resolves the
playing chunk rather than rejecting it, so without that a stopped reply would
have calmly continued into its next chunk. Zero dependency additions in either
repo.

## The companion scope opens four management surfaces (2026-08-18)

Operator direction, and the recorded amendment `BUILD_SPEC_MOBILE.md` §9
requires for any addition to §5.1's table — the seventh amendment in that
spec's §0.2, and, like the sixth, one of its own lines rather than another
spec's. The device gains **memory** (including core memory and pending-revision
approval), **ingestion** (source registration, tool scoping, disable, and the
review queue), **grants** (ledger, eligibility, issue, revoke, reinstate), and
**lifecycle and initiative review** (reports, digests and their resolution, the
inbox, read marks, mutes). Reads and writes both: asked whether to open reads
first, the operator chose full management.

**What stays closed, and why the exclusions are the substance of the
amendment.** Three acts inside opened surfaces remain operator-only because
they forfeit or confer standing authority rather than manage state:
`POST /grants/corrections` suspends a live grant and resets its evidence
window, which is exactly the act `POST /feedback/{id}/escalate` was held back
for on 2026-08-16; and `POST /initiative/classes` with the class mute, unmute,
and retire routes decide whether the system holds a standing licence to speak
unprompted. Whole surfaces stay closed: `/mcp/*`, `/code/*` (Phase 13 §6.1 — a
device may not decide which directories the system can edit), `/schedule*`,
`/template*`, `POST /session/{id}/partition`, and the fix list's read, resolve,
and escalate routes.

**The cost, accepted rather than mitigated.** The companion credential is
compiled into the app bundle (§4) and lives on a phone, so a stolen device now
reaches human facts through `PUT /core-memory`, can delete memories, can
register an ingestion source, and can issue a grant that lets an external
mutation run unattended. Nothing about the credential changed to earn that —
this is a widening of what one already-existing secret can do. The structural
guards that did not move: the operator token still never reaches the device,
there is still exactly one credential class on it, classing is still
deny-by-default so a route added tomorrow is operator-only, and an out-of-scope
request is still Starlette's own 404 byte for byte.

**Harness only.** No `nous-mobile` change; the app has no screens for these
routes yet and gains none by this entry. What landed here is classing, the two
route tables that must agree, and the spec text.

## The Kokoro voice is `am_michael` (2026-08-18)

Operator direction. The 2026-08-17 entry recorded `af_heart` as provisional and
said it "may be replaced rather than defended" once someone listened; this is
that replacement, made by preference rather than by measurement. `am_michael`
is one of the 54 voices already in the deployed `kokoro-voices-v1.0.bin`
bundle, so no new artifact, checksum, or dependency is involved and nothing in
the mobile contract, the four voice stop lines, or the engine benchmarks
changes. Set in `deploy/voice/kokoro-tts.service` and as the bridge's default,
so the two cannot disagree; it takes effect on
`systemctl daemon-reload && systemctl restart kokoro-tts`.

## Voice engines move to Parakeet Q8 and Kokoro-ONNX, with the old pair retained for rollback (2026-08-17)

Operator direction: "Try the rollout." This supersedes the active-engine choice
in the 2026-08-08 voice entry without changing the mobile contract. The
normative spec names generic local STT/TTS base URLs and WAV/JSON shapes, not an
engine, and all four voice stop lines remain unchanged: no persisted audio, no
speech confirmation path, no wake word, and no cloud speech API.

**STT: Parakeet-TDT-0.6B-v3 Q8 on CPU.** The existing `whisper.cpp` 1.9.2
checkout already carries Parakeet support, so only its `parakeet-cli` target was
built. Against the bundled 11-second JFK WAV, live CPU Whisper `small` took
4.31 s cold and 3.17–3.19 s warm. `large-v3-turbo-q5_0` was accurate but took
18.44 s and was rejected. The verified Parakeet Q8 artifact returned the exact
transcript in 1.38 s at four threads and 1.04 s at six; through the final HTTP
bridge it took 1.28 s cold and 1.06–1.07 s warm. Its SHA-256 is
`4d64e9e96c2792186d072fde0034df0ad670cf680a2f53069052ead827fd600e`.

The compatibility bridge accepts the existing `/inference` multipart request
and returns the existing `{text}` JSON. It passes audio to the fixed CLI through
Linux `memfd`, never a named file; argv, model, CPU-only mode, thread count, and
timeout are operator-set environment values. Calls serialize so concurrent
clips cannot multiply the roughly 744 MiB inference peak on this 15 GiB host.
The model exits after each request, leaving the bridge near 11 MiB at idle
rather than holding another resident model beside the LLM.

**TTS: Kokoro-ONNX 0.4.7 on CPU, `af_heart`, provisionally pending the phone
listening ceremony.** The 310 MiB model and 27 MiB voice bundle produced
7.30 s of speech in 1.87–2.06 s and remained below 840 MiB during the isolated
multi-voice benchmark. The live bridge holds one ONNX session, serializes calls,
converts float samples to mono PCM16 WAV in memory, and returned a valid WAV in
0.93 s for the live proxy probe. Model and voice SHA-256 values are
`7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5`
and `bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d`.
Kokoro and its dependencies live in `/opt/nous-voice/kokoro-venv`; this adds no
harness dependency and no import path into the container.

**Deployment and rollback.** `parakeet-stt.service` and `kokoro-tts.service`
are enabled and loopback-only on ports 8892/8893. `whisper-stt.service` and
`piper-tts.service` remain installed with their models, disabled rather than
removed. A failed initial start would have re-enabled both old units; manual
rollback is the same disable-new/enable-old operation. Direct engine probes and
authenticated `/voice/transcribe` and `/voice/speak` proxy probes passed, and
the harness health check remained `ok`. Subjective voice selection and
real-speaker STT accuracy are not established by JFK: the physical-phone
ceremony remains open, and `af_heart` may be replaced rather than defended if
that listening test prefers another voice.

## The freshness control is `maxAgeHours`, and the bound is an hour (2026-08-17)

Third and final setting of the same dial, so the reasoning is recorded once
against all three. `mcp.exa.get_contents` must not answer a question about now
from a page crawled months ago (2026-07-27), and must not refuse a page that
holds good text merely because Exa cannot re-crawl it (2026-07-31). The first
fix sent `maxAgeHours: 0`; the second replaced it with `livecrawl: "preferred"`.

**Why the second was wrong.** `livecrawl` is Exa's deprecated spelling, and the
2026-07-27 entry above already said so before adopting it four days later. It
is not a synonym: the provider honours `"preferred"` as "cache is fine". In the
live database, 13 of the last 15 `get_contents` actions returned
`source: "cached"`, and `action_6fec5` (22:27, 2026-08-17) served a
timeanddate.com page whose own clock read *Aug 15, 12:10* into a question about
today. Probing the API directly on the three URLs production had just fetched:
`livecrawl: "preferred"` returned Met Éireann's 05:30 issuance where
`maxAgeHours: 1` returned the 16:00 one, and AccuWeather went `cached` →
`crawled`. Sending both parameters returns `400 … Use 'maxAgeHours' instead
(livecrawl is deprecated)` — the provider naming its own contract.

**Decision: `maxAgeHours: 1`, fixed in the bridge, not exposed to the model.**
A nonzero bound is the only setting that satisfies both histories, and the
reason is a semantic difference rather than a tuning preference: at `0` no
stored copy is acceptable, so a crawl failure is fatal and a fetchable page
becomes unfetchable; above `0` a failed crawl degrades to the stored copy.
An hour is the granularity of the questions that produced both faults —
current conditions and same-day forecasts. It stays a bridge constant: every
other knob here is operator-set, and a model-set freshness argument is one more
thing to get wrong plus a widened tool schema for the registry and the contract
tests to carry.

**What is knowingly not fixed.** The response carries no crawl timestamp of any
kind, so `source` remains the entire staleness signal and cannot be rendered as
an age. `source: "cached"` therefore stays ambiguous — either "younger than the
bound" or "the live crawl failed and this is whatever was stored". timeanddate.com
is the second case (504 `CRAWL_LIVECRAWL_TIMEOUT` on every attempt) and its
two-day-old page still comes back labelled only `cached`. Refusing it is
precisely the 2026-07-31 regression, so it is left visible to the caller
instead, which is what the tool description already instructs the model to
check.

## An external read is not a mutation gate (2026-08-17)

Operator direction, executed as the M17 pattern: the normative text is
`BUILD_SPEC_PHASE4.md` §0.2, and this entry is the ratification.

**The fault.** `P3_SIDE_EFFECT_GATE_PLACEMENT` refuses any asserted criterion on
a step that holds a tool with `side_effect_level != "none"`. It was written for
the 2026-07-29 uncommanded `create_event`: an asserted criterion is a
self-report evaluated at `complete_step`, after the tool has fired, so on a
mutation it ratifies rather than prevents. But `side_effect_level` cannot tell a
search from a calendar write — both are `"external"` — and Phase 4 §0.1 item 2
*required* that coupling ("Side-effect semantics key off `side_effect_level !=
"none"`", and "Phase 4 code MUST NOT re-classify side effects by `tool_id`").
So a `web_search` step carrying "a result names today's weather" was rejected as
a misplaced mutation gate. On 2026-08-17 that killed 2 of 5 weather tasks, then
4 of 5, at planning, before any tool ran.

**Decision: split reads from writes as a registered capability, not a name
list.** `ToolSpec.external_read_only`, in the shape the 2026-07-27 read-fan-out
amendment set for `parallel_safe` — declared at registration, never inferred
from a name, description, schema shape, or MCP annotation. §0.1 item 2's
prohibition on re-classifying by `tool_id` stands in full; a name list would
violate it, which is precisely why this is a declaration.

**Scope, deliberately one rule.** Only gate placement consults the flag. The
§9.1 verifiability rule, side-effect checkpointing, dispatch preconditions,
confirmation, disclosure, and egress all still key off `side_effect_level`, so
§0.1 item 2's guarantee survives everywhere it was doing work. A read-only step
still owes a deterministic or observational criterion — pinned by its own test.

**Containment.** The registry refuses the flag off the `"external"` level (two
overlapping classifications drift, as the artifact-memory allowlist keeps
teaching); it defaults to `False`, so an omission stays gated; an MCP tool
receives it only from an operator policy bound to the tool's *current*
acknowledged snapshot; and drift revokes it with every other relaxation.
Migration `0024` stores it as 0/1, which the drift revert's NULL-emptiness test
could not see, so that test was widened in the same change. `tests/security/`
pins that `readOnlyHint` grants nothing.

**Ratified read-only tools.** `web_search` and `web_fetch` at registration.
Then, by operator direction and as five separate policy acts:
`mcp.exa.search`, `mcp.exa.get_contents`, `mcp.cloudflare.search`,
`mcp.firecrawl.search`, `mcp.firecrawl.scrape` — each written preserving its
existing policy fields, because the policy surface is PUT and a partial write
would have blanked `confirmation_policy` back to `always`. Firecrawl's two
snapshots were acknowledged as part of this act; the schemas were read first
(`servers/firecrawl_bridge.py`: `scrape(url)` returns markdown,
`search(query, limit)` returns titles, URLs, and snippets, both closed with
`additionalProperties: false`, neither mutating anything). Gmail, Google
Calendar, docling, and nous-status carry no read-only declaration and each
remains a separate operator act.

**Verified live.** Before: 4 of 5 weather tasks rejected at planning. After: 4
of 5 completed in 32–42 s with live forecasts, inside the inline wait, and no
gate rejection has been written since. Offline suite 835 green, ruff clean.

## A criterion's envelope is the harness's to know, and the grammar bounds criteria count (2026-08-17)

Three levers were taken against plan cost after the brevity rule failed. Two
are code and stand; one is a serving flag and was withdrawn.

**Decision 1: the envelope normalization keys on ambiguity, not on purpose.**
`task_105d8803` planned a single step holding four interchangeable *search*
tools spanning two receipt envelopes, and the model hedged the only way
`PLAN_SCHEMA` allows — the same criterion twice, once under `body` and once
under `mcp_result`. `web_search` served the call, the MCP path could never
resolve, the step could never complete, and the task parked holding the answer;
three tasks died this way in one probe run.
`_normalize_content_fetch_criteria` has repaired this exact shape for
multi-backend *fetch* steps since 2026-07-27 and never fired here, because its
trigger asks what the tools are for. `_normalize_envelope_criteria` now runs
over every step after augmentation: more than one search tool means no envelope
is knowable and deep observational paths collapse to the boundary they share;
exactly one tool means the envelope is knowable exactly, so a path written under
the wrong one — guaranteed unsatisfiable as written — is re-rooted onto the right
one. Criteria identical after normalization are merged. The single-tool case and
the 2026-07-27 protected-search-path case both have tests pinning them, because
over-collapsing weakens verification and is the failure direction that entry
warned about. This is the 2026-07-29 lesson again: a repair that teaches one
reader a distinction has to find every reader.

**Decision 2: `completion_criteria` carries `maxItems: 4`.** An instruction
could not bound this — the brevity rule was ignored in the direction that
mattered — and a grammar bound cannot be, at zero prefill cost. `maxItems` was
already vetted against this engine in the 2026-08-17 schema sweep, so it needed
no new live sweep. Four binds the outliers without forcing a choice in an
ordinary plan; `validate_plan` still requires a non-asserted criterion through
the final side-effect step, so the floor is unchanged. Honest accounting: across
the four plans measured after deployment the cap never bound (max 3 per step),
so it is a guard with no demonstrated effect yet, not a measured win.

**Measured after both:** plan tokens fell to a median of **162** against 256
before the levers — llama.cpp's exact figure — with 3 criteria per plan and no
hedged duplicates anywhere. Attribution is not clean: those plans also had one
step where the earlier ones had two, and step count is the larger term.

**Decision 3 (withdrawn): `--enable-prefix-caching`.** vLLM logged
`Prefix cache hit rate: 0.0%` for every request since the swap, and
`arg_utils.py:2604` shows this is an opt-in for hybrid models rather than a
correctness exclusion ("Hybrid models support prefix caching but keep it opt-in
for now while the feature matures"). It was enabled, and the harness change above
was deployed in the same window — so the probe that followed moved two variables
and established nothing. The flag came out first because its failure mode is
silent wrong output, and the engine is back to its known-good configuration. The
re-try is worth doing alone, against an unchanged harness, watching output shape
as well as hit rate. Recorded because the mistake is the point: this is the
codebase's own "hold the snapshot fixed and toggle one variable" rule, broken by
the person who quoted it two hours earlier.

**Still unfixed and now dominant:** `P3_SIDE_EFFECT_GATE_PLACEMENT` killed two
of five probe tasks. `side_effect_indexes` counts any step holding a tool whose
`side_effect_level` is not `"none"`, and every external *read* is `"external"`,
so an asserted criterion on a read-only lookup step is rejected as a misplaced
mutation gate — and nothing tells the planner that a search step counts as one.
That is the next repair, and it needs its own decision.

## The inline task wait is 60 s, and plan prose is not where a plan's tokens are (2026-08-17)

**Decision 1: `[chat].inline_task_wait_s` 45.0 → 60.0.** Forty-five was chosen
against a measured llama.cpp distribution (weather lookups 30.4–42.7 s, nine of
eleven inside the window). The vLLM swap moved that distribution up without
making the engine slower — vLLM decodes 35% faster per token and writes about
1.6× the plan prose over a lookup's four model calls — and the two clean runs
after the contingency-step repair measured 46.6 s and 49.0 s. Sixty covers the
new distribution; the "still running, ask again" fallback is unchanged and still
proven. This is not headroom for a slower engine, and it is not a licence to
stop measuring: if the task distribution moves again, re-derive it.

**Decision 2: a planner brevity rule was added, measured, and removed within the
hour.** It set a length budget for step descriptions and criterion text. On its
own terms it worked — descriptions 229 → 132 chars, criterion text 344 → 190,
both below llama.cpp — and it was still not worth keeping: plan tokens fell only
256 → 228 (11%), because the model met terseness by writing *more* criteria (6
against 4), and a criterion's scaffolding (evidence path, verification class,
validator) costs more than its sentence. Six live weather probes under the rule
produced zero clean answers against two of three before it, with the visible
cause an MCP envelope path written for an HTTP receipt — a recurring fault that
six probes with two moving variables cannot pin on the rule. Removed rather than
tuned, per the house preference for deleting a mechanism that is not paying for
itself; the site keeps a comment with the numbers and the requirement that any
re-add come with a controlled comparison.

What this establishes for future work: **the token cost of a plan is its criteria
count and their scaffolding, not the prose inside them.** A verbosity lever aimed
at prose is aimed at the wrong half.

## A plan step is never conditional on an earlier step failing (2026-08-17)

Amends the last paragraph of *Lookup evidence is durable across receipt shapes
and unordered fallback sets* (2026-07-27), which recorded that lookup
augmentation "tells execution to complete the current step when the missing
facts are deliberately assigned to a later fallback step", and the planner
wording that followed from it: `_INFORMATION_SUFFICIENCY_GUIDANCE` offered
follow-up tools "in the lookup step or in a fallback step".

That reading holds only for a fallback stage that always runs — search → fetch,
which is what llama.cpp planned and what the 2026-07-27 acceptance task
(`task_fb9c6ca9`) executed. It does not hold for a stage guarded by an earlier
stage's failure. Completing a step requires a receipt from that step, so a
contingency stage whose condition turns out false cannot be completed at all,
and `task_1bbdc6b1` (2026-08-17) proved the cost: the forecast was in hand 22
seconds in, and the task still spent every revision trying to dispose of the
unneeded stage before parking at `waiting_for_user`. Three tasks the same
afternoon, all after the vLLM swap, none delivered.

**Decision: the invitation is removed, not qualified.** Every follow-up search
or content-fetch tool goes on the lookup step itself. The rule now names the
mechanism that makes one step sufficient — the tools array is an allow-set, so
execution may satisfy the step through any tool in it and move from one backend
to the next — which is what `augment_fetch_steps` has arranged since
2026-07-24. A second rule states the general form: every step planned is a step
that will run.

Deliberately unchanged: the conditional-side-effect rule and its repair. A
goal-level condition ("if the weather is nice, add the event") still belongs on
the evidence-bearing step, and an empty branch still revises into one no-tool
asserted reporting step. That step reports a condition already evaluated; it is
not a stage waiting to see whether another stage fails.

Verified live on peter-sys: two of three chat-originated weather tasks completed
at zero revisions with a dated forecast, and no run planned a contingency step
or requested guidance. Offline suite 827 passed, 11 deselected; ruff clean.
Detail, including two faults this did not fix, in
`build_history/maintenance/CONTINGENCY_STEP_REPAIR_2026-08-17.md`.

## `uniqueItems` is dropped, and the schema surface is swept against the engine (2026-08-17)

The relevance judge had been dead since the vLLM swap the day before, on one
JSON Schema keyword. `_relevance_schema` emitted `uniqueItems: true`; posted
under `strict: true` that schema returns **HTTP 500 with an empty error
message**, and the byte-identical schema without it answers correctly.
llama.cpp accepted it, which is why it shipped unnoticed, and the judge fails
open by design, which is why nothing user-visible broke while **every
retrieval since the swap ran unjudged** — precision only, 106
`degraded_retrieval {"reason":"judge_error"}` events, no alarm.

**Decision 1: dropped, not moved out of `strict`.** Uniqueness was never
load-bearing. The judge's answer is consumed as `admitted = set(...)`
(`retrieval.py:206`), so a repeated id changes nothing, and the ids are also
`enum`-constrained to the candidates. Keeping the keyword and stripping it at
the client would have preserved a constraint nothing reads at the cost of a
transformation between what the code says and what the engine gets — the
inspection problem that made this hard to find in the first place. Verified
live: the judge admits `profile.employer` and rejects `profile.wife` for
"Where do I work?".

**Decision 2: no other schema is affected — measured, not reasoned.** All nine
structured schemas the harness sends were posted to the deployed vLLM build
under `strict: true`: control, decision, plan (static and tool-enum),
extraction and ingest extraction (lifecycle on and off), relevance,
contradiction, narrative, answer distillation. `uniqueItems` on the judge was
the only rejection; everything else returned 200. The keywords in use —
`oneOf`, `const`, `pattern`, `minItems`/`maxItems`, `minLength`/`maxLength`,
`enum`, `description`, `additionalProperties` — are therefore vouched for by a
real engine rather than by a reading of the spec.

**What stops the third engine surprise.** Two consumers of one registry,
`harness/llm/schemas.py`:

- Offline, `tests/unit/test_model_interface.py` walks every schema and fails on
  any keyword outside `SUPPORTED_KEYWORDS`. That list is evidence from the
  sweep, so widening it is a live act, not an editorial one.
- Live, `tests/live/test_commissioning.py` now posts **every production
  schema** to the configured server. It previously posted a toy schema and was
  green throughout the outage; a ceremony that does not exercise the real
  surface proves nothing about it. Truncation counts as acceptance there — the
  grammar ran — and only a refusal fails.

Neither could have been the *only* fix: the fake model never sees a schema, so
nothing offline can know what an engine rejects, and the allowlist is only as
current as the last sweep.

**Unrelated, found by the same run and left open:**
`test_embeddings_are_stable_across_two_calls` fails against the live embedding
server — the same sentence embedded twice differs by up to 7.7e-5 (969 of 1024
components). It predates this change and is untouched by it. See TODO.

## `[lifecycle].enabled = true`: the 2026-07-24 waiver's re-validation, discharged (2026-08-17)

Peter directed the switch on. This entry is the recorded act the 2026-07-24
waiver demands — *"before `[lifecycle].enabled` is ever set `true`, the waived
evidence must be re-measured and every provisional threshold confirmed or
replaced against the then-real corpus, recorded here"* — and Phase 8 leaves
dormancy. Measurements:
`build_history/phase8/planning/PHASE8_ENABLEMENT_EVIDENCE_2026-08-17.md`.

**Gate evidence, re-measured.**

| Waived item | 2026-07-22 | 2026-08-17 | Disposition |
|---|---:|---:|---|
| ≥ 100 external-provenance memories | 15 | **310** (244 live) | **CONFIRMED**, 3.1× |
| `[ingest].enabled` ≥ 28 days | ~2 days | **25.93 d** from the first durable external memory; **28.97 d** from the first `ingest_items` row | **WAIVED AGAIN**, see below |
| A real contradiction, with row ids | accepted | unchanged | Stands as accepted 2026-07-24 |
| Suite, lint, posture reports | green / waived | suite 824 green, ruff clean; posture reports **still not regenerated** | Regeneration still owed |

**The duration gate is short by two days and was flipped anyway, deliberately.**
The 2026-07-22 memo anchored the clock at the first durable external memory,
which puts the 28-day mark at `2026-08-19T18:20:21Z`. Anchoring instead at the
first `ingest_items` row clears it today at 28.97 days. Rather than pick the
anchor that gives the wanted answer, the honest record is: the operator elected
not to wait the two days, on a threshold that was itself a placeholder no
evidence ever supported. Recorded as a second waiver, not as a gate met.

**Thresholds.**

- `volatile_horizon_days`: **REPLACED, 30 → 7.** The one threshold the corpus
  can speak to, and it contradicts the placeholder. Of 74 supersession-closed
  rows, 57 closed inside one day; median lifetime 0.02 days, p90 5.84, max
  19.04. The live verification run had set a 30-day expiry on a weather reading
  that is wrong within hours. 7 covers the measured p90 with margin.
- `seasonal_horizon_days` (180), `staleness_halflife_days` (90),
  `digest_max_items` (20): **RETAINED PROVISIONAL, explicitly not confirmed.**
  Nothing in this corpus can exercise them — the oldest live row is 36.5 days
  and `contradiction_items` is 0. Converting "not falsified" into "confirmed"
  is the failure this waiver existed to prevent. Noted for the next pass: a
  half-life of 90 against a horizon of 7 can never do meaningful work before the
  sweep's status flip overrides it, so re-derive it *from* the horizon.
- `default_validity_class` (`durable`) and `partition_default` (`personal`):
  unchanged, and both are conservative-by-construction rather than thresholds.

**What turns on.** Classification on both extraction paths (the external one as
of the entry below), the `active → stale` sweep on the existing daily job
cadence, the §6.2 staleness ranking factor, age and class in the
relevance-judge payload, contradiction detection and its digests, and
consolidation across both partitions.

**What does not change.** The 400 rows already stored are entirely `durable`,
and `staleness_factor` decays only `volatile` and `seasonal`, so **no existing
memory is reranked and none is swept**. The 59 stale point-in-time readings stay
exactly as they are — the operator directed that, and no classifier fix retires
them. Only rows written from now on are classified.

**Reversal.** Setting `enabled = false` restores every behavior above; a
leftover queued sweep completes as a no-op (`jobs/handlers.py:100`), and an
operator's archive decision keeps holding, which is the 2026-07-24 M31
deviation 3 working as designed.

**Stop lines.** Phase 8 §9 is untouched by enabling: expiry stays a status flip
and never a deletion, resolution stays operator-only, partition still comes from
the operator's session context rather than model output, digests stay pull-only,
and the "no ranking change while `[lifecycle].enabled = false`" bullet is
satisfied by the switch, not evaded — the ranking change is what the switch is
for.

## Phase 8's validity field reaches the external ingest path (2026-08-17)

**The defect.** `weather.barcelona.current` — "Barcelona, Catalonia, Spain
current weather is 84°F" — was written 2026-08-14 and was still retrievable as
current three days later. Counting the corpus behind it turned up 59 live
point-in-time readings in the same state (58 weather, 1 air quality), and one
structural fact that reframed all of them: **all 400 memories in the store carry
`validity_class = 'durable'`**, because `memory/extraction.py:400` hardcodes the
class while `[lifecycle].enabled = false`. Nothing was misclassifying; nothing
was classifying.

**The mechanism, diagnosed to the fault.** Phase 8 §6.1's classification was
wired into the conversational extraction path only.
`ingest/pipeline.py:INGEST_EXTRACTION_SCHEMA` had no `validity_class` field, so
the ingest call never asked for one, and
`store/memories.py:write_external_candidate_in_transaction` accepted none, so
the insert took the column defaults. All 59 rows are `external_document`,
written by that path. **Flipping `[lifecycle].enabled` to `true` would not have
prevented one of them** — which was the assumption the work was queued under,
and it was wrong.

Whether that gap is a spec deviation is not settled here. What the text says:
§6.1 assigns validity on "the existing schema-constrained control calls"
without exempting external ones, and §6.2's *"human-stated facts never decay
below external memories of equal age"* presupposes external rows carry a class
that can decay. Neither line names the ingest call.

**Disposition: augment, on operator direction.** One field and its plumbing on
the existing path — no second write route, no fallback, no flag beyond the
`[lifecycle].enabled` gate that was already there.

- `ingest_extraction_schema(lifecycle_enabled=...)` mirrors
  `memory/extraction.py:extraction_schema`. Disabled, it returns the
  pre-existing constant itself, so the dormant surface is not a copy that could
  drift.
- `contain_response(..., lifecycle_enabled=...)` widens the exact-shape check by
  exactly one field. The shape stays exact in both directions: absent while off,
  required while on. A class outside the enum resolves to `durable` rather than
  rejecting the candidate — `assign_validity`'s own reasoning, since dropping it
  loses the fact hardest of all.
- `_classified` applies §6.1's rules-first order: the deterministic date rules
  run over the verbatim span first and outrank the model's enum, exactly as a
  user-stated date does on the conversational path.
- `write_external_candidate_in_transaction` gains two defaulted parameters. A
  caller that does not classify writes exactly what it wrote before.

**Partition was deliberately not added.** §6.4 gives the operator's session
context authority over it, and an ingested document has no session, so the field
would have nothing to defer to.

**Stop lines.** Phase 8 §9 is untouched: no automatic deletion (this sets a
horizon, and expiry remains a status flip), no model-initiated contradiction
resolution, no partition from model output, no new dependency, no autonomous
loop, and no ranking change while disabled — the classification is switch-gated
end to end, and the dormant path writes `durable`/`NULL` as before.

**Verified.** Red first: eight new tests failed for the intended reasons before
the change. Offline suite 824 passed, ruff clean. Then live against vLLM through
the real prompt, the real schema, containment, and `_classified`: a page
carrying both kinds produced `barcelona.weather.current` → `volatile` with a
horizon, and `barcelona.geography.status` → `durable` with none.

**What this does not do.** It changes nothing until `[lifecycle].enabled` is
`true`, which remains gated by the 2026-07-24 waiver's re-validation duty, and
it does not retire the 59 rows already written — the operator directed on
2026-08-17 that they stay. Measurements toward that gate are in
`build_history/phase8/planning/PHASE8_ENABLEMENT_EVIDENCE_2026-08-17.md`,
including that the corpus contradicts `volatile_horizon_days = 30`: the live
check above set a horizon 30 days out on a reading that is wrong within hours.

## `edit_file` stays exact-match, and measures what relaxing would buy (2026-08-16)

Peter asked what could be learned from how opencode edits code. Its edit tool
(`packages/opencode/src/tool/edit.ts`) runs nine replacement strategies in
order, progressively relaxing the match: exact, line-trimmed, block-anchor,
whitespace-normalized, indentation-flexible, escape-normalized,
trimmed-boundary, context-aware, multi-occurrence. That ladder is itself the
evidence worth having — nobody writes nine fallbacks unless exact match fails
constantly — and our model is smaller than the ones it was tuned against, so
our miss rate is plausibly worse.

**Three things were taken.** A no-op edit (`old_text == new_text`) is refused
as `edit_no_change` rather than writing the file back unchanged and spending a
round. The nine strategies were sorted by one question — *can this relaxation
select text the model did not quote?* — which is the distinction that decides
everything else. And the answer for the fuzzy tier is yes, with receipts:
`BlockAnchorReplacer` anchors on first and last line and accepts a middle
scoring ≥0.65 Levenshtein, `ContextAwareReplacer` accepts ≥50% matching middle
lines, and upstream #2433 reports the former inserting duplicate closing
braces and cascading into unfixable syntax errors.

**The deepest lesson is upstream #1261, and it is a shape this codebase already
names.** opencode's top-level ambiguity check counts *exact* occurrences while
its replacers match *relaxed* ones, so a relaxed strategy yielding two
whitespace-variants of one logical block passes a uniqueness check that was
measuring something else, and the wrong block is replaced. Two sites
disagreeing about what "a match" means. Any relaxation we adopt must count
matches under the tier that found them, and that requirement is recorded here
rather than left to be rediscovered.

**What was not taken, and why not yet.** No relaxation is applied. The case for
forgiving layout rests entirely on another harness's model, and this codebase
has already paid for assuming a baseline instead of running it — the clock-tool
removal was scored as a win, then a regression, then correctly a regression,
because the before-case kept being assumed. So `apply_edit` stays exact and
`match_diagnostics` computes what a layout-only tier *would* have matched,
recorded as an `edit_match_shadow` event on every miss: the exact count, the
count under indentation-flexible and line-trimmed, and which tier would have
rescued it. Adopting a tier becomes a code change against a rate read off
`events`, and the two fuzzy strategies are not measured at all, because
measuring cannot tell us they are safe.

Only the two layout relaxations are computed — they preserve every token and
forgive indentation and per-line whitespace. Whitespace-normalized and
escape-normalized are excluded with the fuzzy pair: collapsing whitespace runs
makes `a  b` and `a\nb` the same string, and unescaping alters string literals.

**The payload carries derived facts only** — counts, line counts, byte lengths,
the tier name. Never `old_text`. It is model-authored, drawn from a source
file, and can carry a credential; an event payload is durable. Same rule that
has `events` record a secret's pattern name and never its value, asserted by a
test that puts an AWS key in the quoted text and checks it does not appear in
the payload.

**Declined:** opencode's `replaceAll`. Our `expect_count` is the stricter and
better shape — it makes the model *assert* how many occurrences it means, so
ambiguity is a refusal rather than a silent guess at "all of them". Also
declined: its empty-`oldString`-creates-the-file behaviour, which folds two
tools into one; `write_file` already exists and a second path into creation is
a branch the specs and tests would have to keep covering.

Also recorded for whenever a tier is adopted: opencode's
`isDisproportionateMatch` guard, which rejects a match spanning more than
`max(oldLines + 3, oldLines * 2)` lines or `max(len + 500, len * 4)`
characters. It is a cheap backstop against exactly the fuzzy failures above and
buys nothing while matching is exact, so it is not built yet.

`BUILD_SPEC_PHASE13.md` §6.3 gains the third reason and a sentence on the
shadow; no stop line moves and §0.2 is untouched.

## An expired task settles its pending action, and discards a late tool result (2026-08-16)

`tests/store/test_task_properties.py` failed on a four-step sequence —
`planning`, `commit_plan`, `dispatch`, `force_expire` — leaving a task
`expired` while still holding `pending_action_id`. Pre-existing, and found only
because hypothesis happens to generate that sequence; the counterexample is now
cached, so it replays.

`cancel` carries a deliberate two-branch policy (`store/tasks.py`): a tool
already in the network is not killed, because its completion boundary discards
the result and clears the pointer, while an action waiting only on confirmation
never started and is cancelled immediately. `force_expire` had **neither**
branch, so both cases left a `pending` action under a terminal task. The second
case is the real defect: nothing dispatches from a terminal task and no
completion boundary is coming, so that action can never settle. This violates
`tests/store/CLAUDE.md` invariant 5 — the pointer is set and cleared in the
same transaction as the status it implies.

Repaired, not patched: the distinction now lives in one function,
`_settle_pending_action_on_exit`, which `cancel` and `force_expire` both call.
Copying the branch into `force_expire` was declined — two sites encoding the
same distinction is precisely what produced this, and the second site is
exactly what CLAUDE.md's "a repair that teaches one reader a distinction must
find every reader" warns about.

**A second reader was found, and it is the spec-governed half.** The completion
boundary computed `cancelled = task_row["status"] == "cancelled"` at two sites,
so a tool returning after its task *expired* stored its receipt and settled
`completed`. An expired task's late result is as unwanted as a cancelled one's.
Both sites now call `_abandons_in_flight_tool(status)`; the action settles
`cancelled` with `receipt = None` and an `action_denied` event, matching
cancellation exactly. This is a behavior change in receipt handling, which is
why it is recorded here and not only in `PROGRESS.md`.

The property test's invariant was too narrow and was widened with it: a
terminal task may hold a pointer when it is `cancelled` **or** `expired` — the
two exits that can race a running tool — and a pointer under any other terminal
status remains a stranded action and still fails. `tests/store/test_tasks.py`
gains the deterministic pair of the existing cancellation test, because a
repair that only a random sequence can falsify has not been located.

Nothing was removed. 726 passed, `ruff check` and `ruff format --check` clean.

## Phase 13 ratified: Nous may edit code and run sandboxed commands (2026-08-16)

Peter directed that Nous be given coding capabilities. Executed as the M17
pattern: `docs/specs/BUILD_SPEC_PHASE13.md` carries the normative text and this
entry is the ratification. The §0 entry gate is open by the same direction.

**Three options were put, and the maximum-authority one was chosen knowingly.**
The alternatives were stated with their stop-line cost before the choice:
edits without execution (crosses no stop line, ships in days, but the
edit→test→fix loop never closes); a registered command catalog where the
operator names commands and the model picks an id (crosses one, with direct
Phase 5 precedent); and a general shell (crosses three). Peter chose the
shell, and write access to this repository rather than the workspace alone.
Recorded here because §0's provenance paragraph must not be the only place a
future reader finds it: this is an owner-authority decision, not a §7
metric-triggered activation, and `BUILD_SPEC_PHASE4.md` §7 is untouched.

**§0.2 names four bullets across three specs and nothing else.** Phase 4 §9's
"arbitrary code-execution tools" and Phase 5 §0.2's restatement of it —
*both*, because amending one leaves the other standing. Phase 12 §0.1's
workspace boundary and §9's "write access … toward the repository", each
narrowed to strike the repository only; `config.toml`, the database file, and
spec documents keep the prohibition verbatim.

**What was deliberately not amended, and why it matters.** Phase 4 §9's
"autonomous egress outside a task action" stands untouched: the sandbox has no
network namespace, so no command reaches a host whether or not it is
allowlisted. That is the single biggest argument for `bwrap` over a plain
`subprocess` — it keeps a stop line intact instead of amending it, and
`harness/tools/egress.py` is not touched by this phase. Phase 12 §9's "any path
by which model output becomes spec, decision, … or gate input" also stands:
`docs/specs/**` and this file are in the default protected set. Nous may write
code; it may not write the authority that governs it.

**The sandbox was probed before the spec was written, not after.** `bwrap`
fails under Docker's default profiles, and the three relaxations it needs were
each found by a distinct failure: `seccomp=unconfined` ("No permissions to
create new namespace"), `apparmor=unconfined` ("Failed to make / slave"), and
`systempaths=unconfined` ("Can't mount proc on /newroot/proc"). `cap_add:
SYS_ADMIN` was probed and is not needed. With all three, a
`python:3.12-slim` container under `network_mode: host` gave `NET_BLOCKED`,
`SECRETS_HIDDEN`, `WRITE_OK` inside the bind, and `ESCAPE_WRITE_BLOCKED`
outside it. Two flags are load-bearing in non-obvious ways and are pinned in
§6.4.1: `--unshare-all` implies `--unshare-user`, without which no namespace
can be created unprivileged, and the merged-`/usr` base image needs
`--symlink` rather than `--ro-bind /bin`, or `/bin/sh` disappears.

**Two costs are recorded rather than mitigated**, both in §0.3 and `RISKS.md`.
The three relaxations weaken the container→host boundary to buy a
sandbox→container boundary — favourable for the threat this phase introduces,
because the harness process already holds full container authority under
`network_mode: host` with `/secrets` mounted, but genuinely worse for a
compromise of the harness process itself. And the system can now edit the tests
that prove its own boundaries; covering `tests/` in the protected set would
make the capability useless for its main purpose, so the mitigation is
procedural and stated as such — a suite run reported by a Nous task is not
evidence, and §8.1 makes the operator's own run from the deployment tree the
gate.

**Declined.** A separate sandbox container holding the relaxations while the
harness container stays hardened: it needs either the Docker socket
(root-equivalent on the host, strictly worse) or a privileged sidecar with its
own API and audit surface. Recorded in §0.3 for revisit if the harness
container's exposure grows. Also declined: any network opt-in inside the
sandbox, which would amend the egress bullet this phase leaves standing; a
`sandbox = ` config key, because a setting that names a weaker containment is
the fallback §9 forbids; and a `code_commands` audit table, because the action
row, receipt envelope, and `events` rows already carry it.

**Registration is the authorization act**, the Phase 5 pattern ("attaching a
server is the ratification act, performed by the operator with the server's
purpose recorded"). It clears the per-edit park through the mechanism that
already exists — `prepare_write` returning `requires_confirmation` — which is
the same shape as a Phase 9 standing grant clearing confirmation on an action
that already required it, with an operator registration as the authority source
instead of the trust ledger. It grants nothing else: not a wider root, not a
narrower protected set, not any external tool.

**The phone cannot reach it.** `POST /task` is companion-classed since MB7, so
`project_id` is operator-token only and a companion request carrying one is
refused. `start_task` never sets it, so a chat turn cannot reach the code tools
either — `CHAT_TOOLS` is unchanged, and both new tools fail its two policy
properties anyway.

## Independent calls share a round, a repeat is not rerun, and two cures failed (2026-08-16)

A chat turn repeated the same tool call two or three times. Captured at the
model boundary, the decisions were byte-identical — same `tool_id`, same
arguments, three times — so this was never exploration.

The cause is structural. Structured decisions decode greedily
(`llm/client.py:101`), so round N+1 re-derives round N's decision unless the
prompt moved enough to shift the argmax, and very little moved: the turn
appended only the observation, `append_tool_observation` inserts it *before*
the current request, and it is framed as untrusted data. What the model reread
each round was its own question, last and unanswered, above it some tool output
it had no record of requesting. The agent loop hit the same wall and says so
(`agent/execution.py:155`, "the next iteration assembles an identical prompt,
so it repeats the same misdirected decision"); it carries a guard
(`agent/graph.py:369`) and an instruction (`agent/execution.py:72`). The chat
turn carried neither.

Four changes, and an honest split on what each achieved. **Two attempts to cure
the repetition both failed and were reverted; the guard contains it instead.**

**`CONTROL_SCHEMA` is now a `oneOf` over the three actions**, so `tool_id` is
required *by* `call_tool`. Flat `required: ["action"]` permitted
`{"action": "call_tool", "arguments": {…}}` with no tool — captured live — which
`generate_response` can only break on, ending a turn early with nothing
recorded. Same shape and same reasoning as `agent/schema.py:65`: the grammar is
prevention, and the code keeps its own check, because we do not own the grammar.
Verified live; every decision since carries its required fields.

**A repeated `(tool_id, arguments)` is not dispatched again.** It gets an
observation naming what it already has and what it may do instead, since a
refusal that names no alternative is the failure `active_step_hint` exists to
answer. Verified live: three identical decisions now produce **one**
`tool_started` instead of three. Redundant provider calls and their latency are
gone.

**Independent calls run in one round.** `call_tools` carries a list of
`{tool_id, arguments}`; admission is all-or-nothing before anything runs, only
`parallel_safe` tools are eligible, duplicates within a batch are refused, and
observations come back in declared order. Verified live: "what time is it, and
separately what is 17.5% of 3200?" now runs `get_current_time` and `calculate`
in a single decision. `TOOLS_OFFERED_CLAUSE` was rewritten in the same change,
because it said "exactly one tool per decision" — a capability clause is wrong
the moment the turn can do more than it describes.

**A denial names what is allowed.** 11 of 12 all-time denials were for a tool
that was never registered; six were `start_task` reached through the tool
channel. The guidance is a second observation, not a richer receipt, because a
failed receipt's `output` is somewhere completion criteria resolve evidence
paths and a denial is not evidence.

Two cures were attempted and **both failed against the live model**:

1. *Record the turn's own call* before the observation, so the transcript is
   not a result nobody asked for. The model repeated anyway.
2. *Move the observation after the current request*, so the result rather than
   the unanswered question is freshest — plus a harness-authored closing line
   keeping the final position ours, since untrusted content last is a real if
   modest injection concern. Measured with the observation last **and** an
   explicit "never repeat a call whose result is already above" in the window,
   the model still emitted three byte-identical `read_file` decisions.

Both are reverted. Neither earned its keep, and the second moved untrusted
content later in the window for no measured benefit, which is a cost without a
return. `append_tool_observation` inserts before the current request as it
always did.

So the repetition is **contained, not cured**, and the mechanism is not yet
established — "the prompt did not move" is falsified, because the prompt moved
a great deal and the decision did not. What is known: the guard saves the tool
call, never the generation call; small observations (a clock reading) are
followed by `respond` while larger ones (file contents, path lists) are
followed by a repeat. That difference is where the next attempt should start,
and it should start from a measurement rather than from another hypothesis.

## A URL-path hit keeps its result; a credential still costs it (2026-08-16)

The 2026-07-29 repair split the entropy detector's two families — a hashed
segment in a public URL path is a CDN asset, a bare high-entropy token is the
credential backstop — and taught `redact` to name them apart and
`observation._scrub` to weigh them differently. `secrets.check` was left as it
was, and it cannot express the split: `secrets.py:348` returns
`SecretMatch("high_entropy")` for a URL-path hit.

`drop_redacted_results` was the one caller deciding **drop or keep** from
`check`. So the family the earlier repair had declared harmless still cost a
whole result, and for a provider returning one result — `get_contents` on one
URL — cost the entire call, since the gateway turns an empty results list into
`{"redacted": True}`. `trace_ef0adc97` (2026-08-15) lost a page to one asset
URL, which killed the evidence path its completion criterion cited and parked
the task on `guidance_requested`; three successful scrapes in the same task
could not substitute, because the criterion named the dead receipt.
`secret_detected` was 48% of all tool failures across the production record.

**The declined alternative was reusing `_scrub` per item unchanged.** It is
the obvious move — it makes one item's verdict follow exactly the rules a whole
body already gets, and it deletes the duplicated logic. It was implemented
first, and its test went green with an AWS-key item **kept**, redacted in
place. That is what `_scrub` correctly does for a whole body, and it is a
widening of the secret policy on a security boundary, well past the fault being
repaired.

So the kept path is narrower than the whole-body policy on purpose: an item
survives only when its every hit is the URL-path family. Any credential-family
hit drops the item entire, as does anything `_scrub` fails outright, which
keeps the gateway's empty-list hard fail reachable. A `results[]` body can
afford to lose one item and keep the rest usable; that asymmetry is the reason
the stricter rule exists, and it is worth keeping.

`drop_redacted_results` returns `ResultsFilter` rather than a 3-tuple so the
gateway can audit both halves. An item kept through an in-place redaction
arrives at `normalize` already clean, so its own scrub reports nothing and the
redaction would otherwise never be recorded.

Related, and not spec-governed but model-visible: a builtin's input fault now
reaches the receipt as `invalid_input:<reason>` drawn from a closed vocabulary
(`registry.TOOL_INPUT_REASONS`). The previous flattening to `execution_error`
hid ten reasons written to say what to fix, but it was also what kept exception
text — filesystem paths, provider bodies — out of a model-visible receipt. A
reason outside the set still flattens, so both properties hold.

## The clock stays a chat tool: removed and restored the same day (2026-08-16)

`get_current_time` was the most-called tool in the system: 124 calls, p50
0.00 s. Every one spent a control round fetching what the same prompt had
already stated — `grounding_block` carries the local date, weekday, timezone
and offset, `current_instant_block` the sub-second `iso8601`. Its only unique
field is `utc_iso8601`, which `grounding_block` withholds deliberately
(`temporal.py:65-70`, the 2026-07-29 two-day error) and which the instant's
offset makes derivable.

`CHAT_TOOLS` membership is BUILD_SPEC §6.1 step 2 and a capability decision, so
it was removed deliberately and is recorded here — along with the measurement
that reversed it hours later, because the reasoning above is exactly the
reasoning that will suggest removing it again.

**The tool stays.** Measured live against the deployed model, same production
database snapshot, three runs each, minutes apart:

| "what time is it?" | offered | removed |
| --- | --- | --- |
| tool calls | 1 | 0 |
| tasks originated | 0 | **1** |
| latency | 4.0–5.5 s | **13.7–16.7 s** |

Given no clock it can call, the model reaches for `start_task` and answers a
time question by originating a durable task — three times the latency, a worker
slot, and one of the session's originations spent, to learn something already
in its prompt. The tool that looked like pure waste is what keeps the cheapest
question in the system cheap. `AUTO_TASK_CLAUSE` names "anything live,
external, or real-time" as task-worthy, and without a clock tool the current
time reads as exactly that.

The first measurement said the opposite — "2 rounds → 0 rounds" — and was wrong
in two ways. It counted `tool_started` only, so the removed case scored a task
origination as **zero cost**; and its 2-round baseline did not reproduce (the
offered case is 1 round). A control run isolating the schema confirmed the
`oneOf` change was not involved: the flat schema originates the task too.

The durable rule: **count what the turn costs, not what it calls** — tool
calls, originations, and wall clock together. A tool whose result is already in
the prompt is not thereby free to remove; what replaces it may cost far more.

`add_duration` and `next_occurrence` keep naming the CURRENT INSTANT block as a
timestamp source alongside `get_current_time`. That part was independently
correct and survives the revert: both sources are real, in both flows.

## A fix list is not a trust ledger, so feedback gets its own table (2026-08-16)

Nous is used every day and the moments it answers wrong, picks the wrong tool,
or words something badly are the best evidence available about what to repair.
None of it was durable. The record of what to fix lived in the operator's head
and in hand-written files — `RISKS.md`, `TECH_DEBT_REMEDIATIONS_2026-07-26.md` —
which only get written when someone sits down to write them, which is never the
moment the defect is visible. Nothing in the harness could be marked wrong from
the interfaces actually in use.

Phase 9 had built the nearest thing and it does not fit. `corrections`
(`0012_grants.sql`) is FK-locked to `actions(action_id)` and
`record_correction` raises `LookupError` when the action is missing
(`store/grants.py:126-130`), so a bad answer with no tool call has no handle at
all — and a chat turn is exactly the case that needed one. It carries no note,
no category, and no status, so it records *that* something was wrong and never
what to do about it. And it forfeits: a correction against a grant-backed action
suspends that grant in the same transaction and resets its evidence window
(`store/grants.py:135-151`).

**The declined alternative was extending `corrections` in place** — adding
`note`, `status`, and a polymorphic target to the Phase 9 table. It is fewer
tables and it is wrong. The ledger's counts are computed at read time by joining
receipts to corrections (`grants/ledger.py:63-124`), never stored as authority,
so every row added for a different purpose silently changes eligibility
arithmetic. A developer note about verbose wording would subtract trust from a
tool that behaved correctly, and liberal flagging — which is the entire point of
a feedback loop that closes through ordinary usage — would quietly revoke
standing authority. Dev notes and trust evidence are different claims about
different things and do not share a table.

So a separate `feedback` table (`0022_feedback.sql`), with escalation as a
deliberate second act: `POST /feedback/{id}/escalate` writes the Phase 9
correction, links it, and takes the forfeiture consequence in one transaction.
Filing is cheap and consequence-free; spending trust is explicit.

Two boundaries are load-bearing. **The device files but never forfeits.**
`POST /feedback` is companion-classed (`BUILD_SPEC_MOBILE.md` §5.1, amended
above); every other feedback route is operator-only, because escalation reaches
the grant machinery and §9 closes management surfaces to the device. **Feedback
never enters model context** — the readout is the CLI and a generated markdown
file, so notes are write-only from the model's side, and a test asserts the
byte-level absence rather than leaving it to construction. This mirrors Phase 9
§6.5 model opacity for the same reason: a system that can read its own defect
log can argue with it.

The note is human free text reaching durable storage, so it passes the secret
detector at the API boundary like every other such sink, and the audit event
carries ids and the category but never the note — the same discipline
`correction_recorded` already keeps.

**The Phase 9 change is not a spec amendment.** `record_correction`'s body moves
into `record_correction_in_transaction(connection, ...)` so escalation can
compose correction, forfeiture, and the feedback link atomically. §5.1's
forfeiture transaction contract is preserved exactly — that is *why* the
extraction is needed rather than calling the existing function from a second
transaction — and the existing `tests/store/test_grants.py` cases pass untouched.
It is the established `*_in_transaction` idiom already used by
`artifacts.upsert_in_transaction`, `jobs.enqueue_in_transaction`, and
`core.scrub_for_deletion_in_transaction`.

## Gmail Updates is an explicit listing opt-in for transactional confirmations (2026-08-15)

The operator-authorized cross-category diagnostic resolved the contradiction
between the Gmail UI and the bridge: both expected restaurant messages are in
the Inbox, but Gmail's API labels them `CATEGORY_UPDATES`. Can Solé arrived on
August 11 with subject `Confirmation of your reservation at Can Solé`; Can
Vallés arrived on August 10 with subject `Reserva confirmada a Can Vallés`.
The 2026-08-07 Primary-only rule therefore made the original request
impossible even after its query and observation defects were repaired.

Updates is now **opt-in per listing, never a new default**. `list_messages`
accepts strict boolean `include_updates`, default false. True is rejected
without a non-empty query and removes only `-category:updates` from the
provider query. Promotions, Social, Forums, spam, and trash remain
provider-excluded; the 50-message ceiling, metadata-only projection, fixed
output cap, secret boundary, and always-confirmed external action remain.
This is narrower than turning the tool into an all-mailbox reader and makes
the scope expansion visible in the action arguments the operator confirms.

Reservation discovery uses the bounded multilingual query
`(reservation OR reserva OR booking) newer_than:14d`, with
`include_updates:true` and `max_results:50`. The explicit OR matters because
bare Gmail terms are literal AND; `reserva` is what admits the Spanish Can
Vallés subject. If that result is truncated, the catalog names Gmail's exact
absolute split syntax, `after:YYYY/MM/DD before:YYYY/MM/DD`, and the universal
execution contract still prohibits an absence claim from a prefix. Listings
still expose no snippet or body, and this change adds no Gmail or Calendar
write authority.

## Known Gmail listing rows redact fields; unknown shapes still fail closed (2026-08-15)

The generic MCP observation boundary drops an entire `results[]` item when
the secret detector matches anywhere in its serialized form. That is still
the default. Gmail's `list_messages` is now one deliberately narrower
exception: when, and only when, an item has the bridge's exact six-field,
body-free projection and expected types, the gateway redacts the unsafe field
in place, adds `redacted_fields`, and rescans the result. A shape with any
unknown field still reaches the generic whole-item drop unchanged.

This exception is necessary for completeness, not convenience. Live Primary
mail contained ordinary sender addresses that crossed the high-entropy
threshold only after JSON punctuation was added. The old policy silently
removed those messages from an otherwise successful listing, so a caller
could turn "a matching row was redacted" into "no message matched." The
field boundary is fixed in code rather than inferred from arbitrary MCP
output; `from`, `subject`, ids, timestamps, and labels are all treated as
untrusted, and even a wrapper-only detector hit replaces that entire field.
Raw detector matches, wrapper-only matches, and the final serialized row are
covered separately. Audit events retain detector pattern names and counts,
never the matched value.

The Gmail discovery contract was tightened at the same boundary. Bare search
terms are literal AND terms, and `truncated: true` is only a prefix: the
execution contract requires split date windows before an absence claim. The
first repair used date-only discovery and retained every category exclusion.
The operator-supplied restaurant name later exposed the independent Updates
classification defect, superseded by the explicit opt-in decision above.
Listings still expose no snippet or body, `get_message` remains a separately
confirmed one-message read, and no Calendar or Gmail write was added.

## The origination cap counts work in flight, not work ever done (2026-08-15)

`[chat].auto_task_max_per_session` was enforced against
`SELECT COUNT(*) FROM tasks WHERE session_id = ?` — no status filter — so
completed, failed, cancelled, and expired rows kept occupying the allowance
forever. The cap was a lifetime quota wearing a concurrency limit's name.

**The defect is what it does to a long-lived conversation, which is the shape
the phone holds open.** `nous-mobile` re-pins the session from each reply
(`src/voice/conversation.ts:127`) and a §6.5a conversation session runs
hands-free until the human taps out, so three originations across an
afternoon left every later turn permanently unable to act. A terminal REPL
session churns often enough to hide this; the phone does not, which is why it
surfaced there first.

**The refusal was also false.** It said "wait for that work to finish" —
naming an alternative that could never work, the failure mode `CLAUDE.md`
already records against recovery messages. It now reports what is running and
names two alternatives that are both true: wait for one to settle, or start a
new conversation.

Repaired rather than augmented: no flag, no second counter, no config switch
to choose semantics. `count_for_session` is renamed
`count_in_flight_for_session` and excludes `TERMINAL_STATUSES`, because a
stale name is how the next reader re-derives the wrong bound.

**This is not a spec amendment.** `BUILD_SPEC.md` §6.1's 2026-08-09 amendment
requires that origination "MUST be capped per session by
`[chat].auto_task_max_per_session`, enforced in code rather than by prompt",
and that remains exactly true. What changes is what the number counts, and
with it the 2026-08-09 entry's "caps durable work per conversation" bullet
below, which should now be read as *concurrent* durable work. The safety
property it was written for is untouched: a confused model or an injection
loop still cannot exceed the cap, because tasks it spawns are in flight by
definition and settle only by doing bounded work. The value stays 3.

## The chat progress stream is ratified as MB8 (2026-08-15)

Ratifies `docs/design/DESIGN_CHAT_PROGRESS_STREAM.md` on the M17 amendment
pattern, at operator direction. The note was written against the deferral in
`BUILD_SPEC_MOBILE.md` §1 and held shut by its §9; both now move, and the
harness half is an amendment to `BUILD_SPEC.md` §6.1 step 7.

**The premise was re-measured before ratifying, and it is stronger than the note
claims.** The note argues from `DECISIONS.md` 2026-08-10's single ~42s sample
against a 45s ceiling. Across all 24 chat-originated tasks the median is **39.0s
and only 62% settle inside `inline_task_wait_s`** — so more than a third of
these turns already fall through to the "still running, ask again" fallback,
with a tail to 211s and one park at 4.2 hours. Today's planning and denial
repairs cut the weather goal from 47.5s to ~28–33s and do not change this: the
interface is mute for the whole of it either way.

**What is ratified is the progress stream and only the progress stream.** Token
streaming of reply text is moved from "deferred" to **prohibited outright**, and
§9 now carries four lines in place of the one that deferred SSE: no partial or
pre-commit reply text on any transport; no second transport; no client-side
reconnection; and no content in a non-terminal frame. §5.1's biconditional — a
reply is visible to a client if and only if it is durable — is what those lines
exist to preserve, and it is now also a row in `CLAUDE.md`'s invariant table
against `api/routers/chat.py` and `store/sessions.py:commit_turn`.

**§11's four open questions are closed.**

*Q1 milestone numbering* — **MB8, one milestone spanning both codebases.**
`BUILD_SPEC_MOBILE.md` already governs two repositories that way and the halves
are useless apart: a stream nothing consumes proves nothing. The harness half
carries a `BUILD_SPEC.md` §6.1 amendment under an MB number, which is the one
untidy consequence and is preferred to landing the feature in two disjoint
pieces.

*Q2 heartbeat interval* — **measured, not guessed.** The note called 15s "a
guess against tailscale's behavior"; it did not establish what the path is. It
is `tailscale serve`, reverse-proxying `https://peter-sys.tail8078de.ts.net/nous`
to `100.105.88.79:8321`. A real `POST /chat` held **51.5s with zero bytes across
that proxy and returned HTTP 200** with a complete answer. The proxy is
therefore not the binding constraint at the proposed interval; 15s stands as
conservative, and the heartbeat's remaining justification is intermediaries on
other networks and letting a client distinguish working from hung.

*Q3 `expo/fetch`* — verified present in the tree at Expo 54.0.36:
`FetchResponse.body` is a real `ReadableStream<Uint8Array>`
(`node_modules/expo/src/winter/fetch/FetchResponse.ts:24`, constructed at :33).
**The hardware spike remains genuinely open** — no device build has been
verified at all (the mobile posture rows already say so), and the documented
fallback stays `XMLHttpRequest` with incremental `responseText`, which adds no
dependency either.

*Q4 progress line on the phone* — **collapse to a one-line summary** under the
completed turn ("took 33s · 2 steps · 3 tools"), tapping through to the task
detail screen the app already has. It is durable state, so it re-renders from
`GET /task/{id}` on reload and needs no storage. The CLI's line stays ephemeral
per §4.4.

Nothing is built by this entry. MB8's §0 entry gate is this ratification, and
the note's §4.3 names the one hazard the build must repair in the same
milestone: `track_chat_activity` releases the idle gate when a
`StreamingResponse` *starts*, so the middleware must wrap `body_iterator` or
background work runs against a live turn for its whole life.

## `--cache-ram` stays at its 8192 MiB default; the swap hypothesis is falsified (2026-08-15)

Measured and **not** adopted, per `run-llm.sh`'s standing rule that flags are
measured before adoption and never retried from theory. Recorded so it is not
retried from theory either.

The hypothesis was mine and it was wrong. `llama-server` holds 8.3 GiB resident
and 6.3 GiB swapped on a 15 GiB box, with the ~8 GiB prompt cache its largest
swappable allocation — so, I reasoned, half the cache that exists to avoid
recomputation is on disk, a "hit" faults from there, and a *smaller* resident
cache might be faster. 4096 MiB was chosen because ~4 GiB is roughly what the
box actually keeps resident.

Both arms ran the same three goals twice from a cold `llama-gen`:

| | 8192 (default) | 4096 |
|---|---:|---:|
| requests | 63 | 60 |
| prefill total | 173.8s | 192.8s |
| prefill per request | 2.76s | 3.21s |
| **ms per token re-read** | **0.945** | **0.928** |
| KV reuse | 59.5% | 55.7% |
| fully cold | 5 (13.1s) | 5 (13.2s) |
| peak cache | 5 prompts, 8,140 MiB | 2 prompts, 3,846 MiB |
| RAM available after | 2,666 MiB | 5,984 MiB |
| `llama-gen` RSS | 8.2 GiB | 4.7 GiB |

The per-token rate is the answer: **0.945 ms against 0.928 ms — identical.** A
swapped-out cache is not measurably slower to restore, so the premise fails. The
whole difference in total prefill is reuse: a smaller cache holds fewer
prefixes, 55.7% against 59.5%, so 23,820 more tokens had to be re-read. The
mechanism is clean and it points the wrong way for latency.

What 4096 does buy is **3.5 GiB of RSS and 3.3 GiB of available RAM** for ~16%
more prefill time. That is a real trade and worth remembering if memory pressure
ever bites something else on this box — unsloth studio shares it — but it is not
a speed win, and this thread was about speed. Reverted;
`/root/run-llm.sh.bak-2026-08-15` holds the arm's version.

Going *higher* than 8192 was not tried: available RAM at 8192 was already 2.7
GiB with `llama-gen` 4.1 GiB into swap, and a larger cache on this box risks
thrashing services it shares with rather than winning back reuse.

**The residual finding stands and is not a cache problem.** 23 of 204 requests
over 2026-08-14 were fully cold at a cost of 50.2s, and evictions do happen (67
that day). But cold calls cost the same 13.1s in both arms, so the cache size is
not what determines them.

## Exa stays: the content-fetch trial is settled on production evidence (2026-08-15)

`mcp.exa` was registered 2026-07-19 as a trial "against ratified web_search;
keep/drop by comparison protocol in DECISIONS", and the comparison was never
run. This settles it: **keep**, on the 140 real calls the store already held.

I proposed dropping it earlier today and was wrong. That proposal came from one
sample — in `task_aa4f446e`, `mcp.exa.get_contents` returned Weather Underground
navigation chrome tagged `source: "cached"`, the model rejected it and called
`mcp.firecrawl.scrape` instead, and I attributed ~5.5s of round-trips to a
redundant backend. Across the corpus that reading does not hold.

| | calls | completed | median output | thin (<400B) |
|---|---:|---:|---:|---:|
| `mcp.exa.get_contents` | 74 | 57 (77%) | 4,495 B | 17 |
| `mcp.firecrawl.scrape` | 66 | 49 (74%) | 6,787 B | 20 |

Within three points on success, and the paired usage is what decides it. Of 74
tasks that called either backend, 21 called both; in 10 of those the second ran
*only because the first had failed*, and the rescue went both ways — **firecrawl
rescued exa 6 times, exa rescued firecrawl 4 times**. Neither is a passenger.
Solo usage is near-even (firecrawl 25, exa 28), and the model picks exa first
about as often as firecrawl (12 against 9), with no evidence either order is
better.

So the redundancy `augment_fetch_steps` was built for (DECISIONS.md 2026-07-24,
2026-07-27) is doing real work: four tasks completed only because exa was there.
Dropping it to save a round-trip would have traded four rescues for one bad
sample. `web_fetch` has never been called at all — recorded, not acted on, since
it reaches only the egress allowlist's infrastructure hosts by design.

## Three repairs found by probing the planning change (2026-08-15)

All three surfaced while live-probing the change below, and all three predate
it. No spec text moves: `BUILD_SPEC_PHASE3.md` §6.3's plan-commit rules 1–4 and
§6.4's decision loop are untouched. Recorded here because two of them refine
mechanisms this file already owns, and the third changes an operator-facing
signal.

**A denial names the rule it broke.** `graph.py:tool_admission` has named the
step's own tools on a `tool_not_allowed` denial since 2026-07-29 — its comment
says why: a refusal that states only what was refused leaves the model to send
the same thing again. The branch immediately beneath it, which catches every
`ArgumentsInvalidError` from `gateway.prepare`, carried nothing. `list_directory`
was denied `path_denied` on identical arguments three times and died on
`max_consecutive_failures` with zero tool calls (task_a8ec36d0 2026-08-15;
task_f252be27 2026-08-01; task_c4cfe838 2026-07-20). Repair, not augmentation:
the guard is right and stays, and `argument_denial_details` supplies what the
sibling already supplied. Only the *rule* travels, never a suggested value —
inventing an argument here would put harness-authored tool input one step from
dispatch. `path_denied` was deliberately **not** added to
`POLICY_DENIAL_REASONS`: a policy denial can never succeed with any argument,
whereas a path denial succeeds with a different path, so a replan is heavier
than the fault warrants. Verified live: the same goal now completes in 14.5s,
the denial fires once, and the model corrects on the next decision.

**Fetch-criterion normalization fires whenever backends are interchangeable.**
`_normalize_content_fetch_criteria` was written for this exact failure — its
docstring says "a provider-specific path makes the step impossible to complete
after a successful alternate call" — but ran only under `not searches`, while
`augment_fetch_steps` also adds backends to steps that declare a search tool.
Those skipped it. task_a9fdd87e (2026-08-15) wrote an Exa-shaped path, Exa's
call failed, Firecrawl succeeded with a different envelope, and the step became
uncompletable; it spent its revisions on `P5_REVISION_CHANGES_NOTHING` and
parked. That step shape has occurred 27 times since 2026-07-27. The condition is
now "more than one content-fetch backend on the step", which is when
interchangeability actually arises.

The criteria are normalized *per criterion*, not per step, because collapsing a
mixed step's search criterion to `latest.output` would let it complete without
ever verifying a URL was found — weakening a check rather than repairing one.
Search and fetch are not separable by path shape (`mcp.exa.search` and
`mcp.exa.get_contents` are both under `mcp_result`), so the discriminator is
receipt history: `validators.offered_tool_paths` for the step's own search
tools, the same projection the 2026-08-08 planning offer already uses. With no
history nothing is protected and every deep path collapses, which is the safe
direction — an over-collapsed criterion is weak, never unsatisfiable. Verified
live: the same goal now completes in 31.1s with criteria
`[latest.output.body.results.0.title, latest.output, latest.ok]` — search
preserved, fetch collapsed.

**A dead job for a closed task is not a degradation.** `/health` computed
`degraded = queue["dead"] > 0`, and the queue's only remedy was `requeue`, which
does no work for a task the state machine has already closed. Three such rows
from 2026-08-01 and 2026-08-06 held the container unhealthy for 159 consecutive
checks — long enough that the signal no longer distinguished a new fault from
the old ones. Repaired first: `jobs.dead_needing_attention` excludes only dead
`agent_step` jobs whose payload names an already-terminal task, and everything
else still counts, including a dead job naming no task at all — the default is
that a dead job needs a human. The raw count still travels in the report beside
a new `dead_actionable`, so the rows stay visible rather than being hidden by
the fix.

*Corrected the same day, before landing anywhere else.* The exemption first
keyed on the terminal task alone, regardless of job kind. Restarting `llama-gen`
for the cache experiment below killed two `extract` jobs mid-flight, whose tasks
had *completed* — so their turns' memories were never written, and `/health`
reported `ok`. That is precisely the loss this signal exists to surface:
requeuing a dead `extract` still does the extraction, so its work outlives its
task, while requeuing an `agent_step` for a closed task does nothing. The
exemption is now `agent_step` only. Both jobs were requeued and ran; the one
remaining actionable row is a 2026-08-06 `extract` for an expired task, left for
an operator judgment rather than cleared.
Then augmented: `jobs.discard` and `jobs discard <id>`, the counterpart to
`requeue` and the reason a dead row was previously permanent. `/health` now
reports `ok` with `dead=3` still shown.

## The planning call offers no callable tool signatures (2026-08-15)

Amends `BUILD_SPEC_PHASE3.md` §6.2 (post-build amendment, same date), narrowing
the 2026-07-15 amendment's "callable schemas remain restricted by goal during
planning" to the empty set. The decision-loop half — schemas scoped to the
durable active-step allowlist — is untouched, as is §6.3.

Origin was a latency question, not a design one: the operator asked why a
weather answer took 48 seconds. `task_aa4f446e` measured 47.55s, of which 39.28s
was inside the model and **26.07s was prefill** — more than decoding, tool
calls, retrieval, SQLite and the job queue combined. The single largest item was
the planning call at 15.11s, a 13,393-token prompt with zero cache reuse. Of
that prompt, 4,504 tokens were JSON input signatures for all 34 tools authorized
to the goal, measured against the live registry. The committed plan named three.

The repair is a removal, and it is one line: `agent/plan.py` passes
`tool_schemas=[]` where it passed `registry.schemas(allowed_tools)`. A plan
proposes; it calls nothing and writes no arguments, so a signature describes an
operation that call cannot perform. Identity is what naming a tool takes, and
identity still arrives twice — the capability catalog's
`available_for_current_goal` flags and the instruction's explicit tool-ID line —
so §6.3's "the prompt and schema carry the same exact allowlist" holds
unchanged, and `P1_TOOL_ALLOWED` and the gateway still enforce it independently
of the prompt.

**Empty, not absent.** The first shape tried omitted the block outright and was
withdrawn on reading §6.2: the verbatim execution contract references the list
("an empty TOOL SCHEMAS list only means the current step may not call a tool"),
so an absent block leaves a MUST-carried sentence pointing at nothing. Empty is
also simply true during planning, and it reduced the change from a signature
change plus conditional message assembly to a single argument.

Measured cold-to-cold on the live deployment: plan prompt 13,393 → 6,490 tokens
processed, plan call 15.11s → 9.68s. The 4,504-token share is ~3.8s at the
measured 1,177 tok/s prefill rate; the remainder of the gap is an empty
prior-session block in the probe session and is not claimed for this change.

Verified live rather than offline, per `tests/CLAUDE.md`: eight real goals across
two deploys planned with correct tool identities in every case, and the weather
goal reproduced its pre-change plan byte-for-byte in shape — two steps, same
tools, same criterion classes. Two probe failures were investigated and both
predate the change: `path_denied` on `list_directory` (also 2026-08-01 and
2026-07-20) and a `P5_REVISION_CHANGES_NOTHING` park on a step mixing a search
tool with its fetch fallbacks (that step shape appears 27 times since
2026-07-27, twice on 2026-08-15 before the deploy).

**Three sibling levers were considered and not taken.** Removing the
`complete_step` model round-trip (8.4s of the 47.55s) was proposed and
**withdrawn**: `build_decision_instruction`'s `active_step_ready` branch asks a
question `evaluate_criteria` cannot — whether the observation is *semantically*
sufficient — and `task_aa4f446e` is the counterexample, where
`mcp.exa.get_contents` satisfied both of step 2's criteria mechanically
(`latest.output`, `latest.ok`) while returning Weather Underground navigation
chrome, and the model rejected it and called `mcp.firecrawl.scrape` instead.
Auto-completion would have finished that step on nav chrome. Speculative
decoding was proposed and withdrawn as **already in force** — `--spec-type
draft-mtp` since 2026-08-01, re-verified on the 3.8 swap, 0.68 draft acceptance
observed on the plan call. Prompt-cache tuning is diagnosed but not actioned;
see PROGRESS.md and the verification record.

## Qwen3.8-27B is the generation model, and the harness needs no change for it (2026-08-14)

Operator swapped `/root/run-llm.sh` to `Qwen3.8-27B-UD-Q4_K_XL` (unsloth), with
`--temp` 0.6 → 0.4 and `--top-p` 0.95 → 0.9. The served model and its flags are
deployment rather than spec-governed scope, but the *identity* of the generation
model is a recorded decision — this supersedes "Qwen3.6-27B stays the generation
model" (2026-08-10). Rollback is `/root/run-llm.sh.bak-2026-08-14`.

Every harness assumption calibrated against 3.6 was re-measured rather than
re-derived, because none of them is offline-provable: the fake LLM answers what
it was scripted to answer. Four held — the `json_schema` grammar is in force
(16-token document against a one-document schema), thinking stays off so
`reasoning_headroom_tokens = 0` is still correct (no `reasoning_content`
returned), cold start is ~30s against 32s so the `[jobs]` 56s retry span still
covers it, and all four `tests/live/test_chat_probes.py` probes pass, including
the session-dependent fourth against a hand-seeded completed task. The prompt
clauses in `api/routers/chat.py` were shaped against 3.6 by live probe and
carry an explicit instruction to reword only on fresh evidence; that evidence
was re-gathered rather than assumed to transfer.

**Two candidate changes were measured and rejected — no augmentation.**

*Per-request `reasoning_effort`.* 3.8 exposes it, and `run-llm.sh` named the
harness work it would need (per-call-kind headroom). On the real plan call at
the deployed 900-token cap, every effort level spent the entire budget on
reasoning and returned an unterminated document — the Muse-Glimmer failure
reproduced on 3.8. The levels barely differ in reasoning volume (3770 / 3889 /
4036 chars), so the knob does not throttle the thing that would have made
per-kind headroom tractable. Given 4096 tokens of headroom, `low` planned worse
than no thinking (it skipped search and scraped a URL invented from the model's
prior) and `medium` matched the baseline plan for 4.2x the latency. There is no
measured quality gain to buy. `reasoning_headroom_tokens` stays a single scalar
at 0.

*A `[llm]` sampling section.* `llm/client.py:chat` sends no sampling parameters,
so the plain final call of every chat turn inherits the deployment's. That is
the only surface the temp change reaches — structured calls pin `temperature: 0`
and are greedy, verified by five byte-identical runs of the real plan call.
Measured at 0.4/0.9 against 0.6/0.95: four distinct generations each, no
degeneration, no collapse in variety, latency within noise. Pinning it in config
would duplicate a control the deployment already owns and create a second place
for the two to disagree, for no measured gain.

**Recorded, not repaired:** the relevance judge is a generation call
(`memory/retrieval.py:161`), so retrieval admission moved with the model even
though the embedding model did not. Its 2026-07-12 A/B label set
(`data/injection_judgments.jsonl`, still referenced by `eval/relevance.py` and
`eval/review.py`) is not on disk anywhere on this host. An equivalent rebuilt
from the golden facts scores recall 50/50 and precision 50/50, but that set is a
ceiling test. A 12-case precision-sensitive set scored 10/12 with zero forbidden
admissions and two missed admissions of the same shape — a relational fact
("Wife is named Sarah") not admitted on social questions. There is no 3.6
baseline, so the direction is unknown and it is not worth a service swap to
find out. Full tables, the seeded probe session, and the reproduction method:
`build_history/operations/MODEL_SWAP_QWEN38_2026-08-14.md`.

## A registered validator name is not enough to commit its call (2026-08-14)

Live task `task_5cb59381` located a deterministic plan-commit fault, not a tool
failure. Its two `next_occurrence` receipts both contained the exact requested
timestamp, but its criterion was
`observation_equals(target, latest.output.iso8601, ...)`. The first argument
was the signature placeholder rather than `latest`; the second copied the
target prefix used by observational evidence even though validator paths are
relative to their separately supplied target. Runtime therefore looked for an
action literally named `target`, returned `observation not found`, and the task
looped until unchanged-plan protection parked it. The calendar mutation never
dispatched.

**Repair, not removal or augmentation.** Exact receipt equality is a real gate
before an external write, so removing `observation_equals` would weaken the
plan. A fallback that reinterpreted `target` or stripped a duplicated `latest`
at runtime would preserve malformed plans and create a second syntax. The
existing contract is repaired at its owning boundary instead: after confirming
the validator name is registered, plan commit now checks exact arity, requires
a receipt target of `latest` or the normative `action_<8 hex>` shape, and
requires the JSON path to start at a receipt-envelope field. Runtime's explicit
action-ID behavior remains unchanged.

Malformed calls reject as `P2_VALIDATOR_CALL` before the plan is persisted.
The rejection names the bad call, its precise syntax error, and an executable
replacement, so `produce`'s one retry can repair rather than guess. Planner
guidance now states the otherwise easy-to-miss distinction directly:
observational evidence is `latest.output.iso8601`, while the equivalent exact
comparison is `observation_equals(latest, output.iso8601, expected)`.

**Removed:** the gap in which `is_registered` validated only the function name
and allowed a call guaranteed to miss its observation. The production string,
a correct-target/wrong-path sibling, wrong arity, and an unknown name are one
parameterized rejection invariant; the existing valid evaluator cases remain
green. This tightens Phase 3 §6.3's deterministic plan-commit validation and
does not amend its validator set or stop lines. The wording was probed against
the real model with the production context classes present; it returned
`observation_equals(latest, output.iso8601, "2026-08-21T13:00:00-04:00")`
and the equivalent `output.weekday` comparison on the first planning call.

## docling-mcp ratified for local document reading, contained by a first-party launcher (2026-08-12)

Operator direction: install docling and integrate it as a tool for reading
PDFs. The first shape considered was the obvious one — `docling` as a library
behind a new builtin `read_pdf` beside `read_file`. It was rejected before any
code: docling's PDF pipeline needs `docling-ibm-models`, and with it torch,
torchvision, and transformers. That is ~1.6 GB of new import surface inside the
process that holds the database, the egress gateway, and the secret detector,
to serve one file format. The dependency allowlist exists to prevent exactly
that, and widening it here would have bought nothing the MCP path does not
already give.

**Attached instead as the seventh MCP server**, and the first one the operator
did not write. Phase 5's ratification model is what made this cheap: a stdio
server is a separate process, so `docling-mcp` is not a harness dependency, its
tools arrive deny-biased, and nothing in `harness/` imports it. `mcp.docling.*`
is registered at `side_effect_level = "external"` like every MCP tool, which
means chat turns cannot reach it — reading a PDF is task work, originated from
chat by `start_task`.

**The risk row above it drove the design.** The unsandboxed-stdio row
(2026-07-18) says to revisit "before attaching any binary not built or audited
by the operator". A 1.6 GB dependency tree cannot be audited line by line, so
the ratification burden was paid as containment instead, in
`servers/docling_stdio.py` — a first-party launcher that is the only way this
server starts. It matters because every dangerous default here is an
environment variable that would otherwise be typed once into an `mcp add --env`
line and never seen again:

- **Conversion mode defaults to REMOTE.** Left alone, `docling-mcp` ships every
  document — including the local file the operator only wanted parsed — to a
  `docling-serve` endpoint. The launcher forces `local`, blanks the service
  URL so an inherited value cannot re-enable it, and disables the remote
  fallback.
- **A cache miss downloads weights from huggingface.co.** The launcher sets
  `HF_HUB_OFFLINE=1` against a bundle-local artifacts directory and *refuses to
  start* when a weight is missing. Refusing matters: with the offline flag set,
  a missing artifact would otherwise surface as a torch stack trace on a call
  the operator is waiting on, and the temptation then is to unset the flag.
- **The environment is replaced, not extended**, so the bearer token, a proxy,
  or a HuggingFace credential the harness happens to carry does not reach a
  process that runs as our own OS user.
- **Only `conversion` and `manipulation` load.** `generation` writes files and
  `save_docling_document` has no argument for where — it falls back to a
  `_cache` directory inside its own site-packages, which is mounted read-only.
  The registry has no per-tool filter, so argv is the only place this can be
  decided.

**Not baked into the image, and not in the harness venv.** The bundle is built
by `deploy/docling-mcp/build.sh` into `/opt/docling-mcp` and mounted read-only
at the identical path, because the `mcp_servers` row names it as an absolute
`--bundle` argument. It is built *inside* `python:3.12-slim` — a virtualenv is
not relocatable across interpreters, and one built by the host's Python
resolves to an interpreter path the container does not have. Torch is the CPU
build deliberately: the GPU serves llama.cpp, and a document conversion must
not contend for VRAM with generation.

**Two defects found while getting a real PDF through it**, both fixed in the
build rather than worked around at call time. `rapidocr` pulls `opencv-python`,
which links `libxcb`/`libGL` — absent from a slim image — so the first
conversion died with `libxcb.so.1: cannot open shared object file`; the build
swaps in `opencv-python-headless`. And TorchDynamo's inductor backend needs a
C++ compiler the runtime image does not carry, so `TORCHDYNAMO_DISABLE=1` is
set in the launcher rather than adding a toolchain to the image.

**Attached live** as `mcpsrv_2d5de792`, eight tools, every one at the
deny-biased default. Two ceremony facts are worth carrying forward, both now in
`deploy/docling-mcp/README.md`: `mcp test` cannot precede `mcp enable` — they
share `manager.connect`, and `_specs` refuses a row that is not yet enabled, so
`test` first returns a 502 that looks exactly like a broken binary — and
`--arg=--bundle` needs the `=` spelling, since argparse reads a bare
`--arg --bundle` as a missing value.

**Measured**: a 12-page text PDF converts in 25.6 s inside `nous-harness:latest`
with OCR and table structure enabled, which is why
`convert_document_into_docling_document` is ratified with a 300 s policy
timeout instead of the 30 s `[mcp].default_timeout_s` — the default would have
failed every real document. Evidence in
`build_history/phase5/verification/LIVE_DOCLING_ATTACH.md`.

**The `source` parameter was closed the same day, after the question "is there
a way to use docling without providing an external URL?".** It takes "a URL or
local file path" in one field, and both branches were unbounded: docling
fetches a URL itself, outside `harness/tools/egress.py` and so outside the host
allowlist and DNS pinning, and an absolute path is read outside the jail
`read_file` sits in, because an MCP schema carries no `workspace_path` format
for `gateway._validate_paths` to act on. `/secrets` is mounted in this
container and docling parses plain text perfectly well, so the second branch
was the sharper of the two.

The measurement that decided the shape: a full local conversion — layout,
tables, OCR — completes with **every AF_INET/AF_INET6 connect denied and none
attempted**. The transport is pipes, the weights are on disk, `HF_HUB_OFFLINE`
stops the resolver. So a blanket egress ban costs nothing, and `deny_egress` in
the launcher takes it; `confine_sources` refuses a URL, an outside path, and a
traversal in ~50 ms before any conversion cost. Both verified live against a
URL, `/etc/hostname`, `/secrets/gcal-oauth`, and `..`-traversal.

**Rejected: network-namespace isolation**, which the risk row had proposed.
`unshare -n` is denied inside the container, and enabling it means granting
`CAP_SYS_ADMIN` — effectively root — in order to *reduce* reach. A Python-level
ban in a process we already own is the smaller grant for the same outcome.

**Also adopted: the launcher rewrites the two conversion tool descriptions.**
docling's own wording offers a URL, which is true upstream and false here, and
`gateway._failure_reason` collapses every MCP failure to a flat `mcp_error` —
deliberately, since the text is server-authored — so a refusal reaches the
planner with no reason attached. The description is therefore the only channel
that can teach the boundary, and it is better that the model never forms the
intent than that it learns from a denial it cannot read. The cost is honest:
a description reaches the snapshot hash, so every launcher change revokes
relaxed policies until the next connect (§6.6 working as designed), and the
ceremony now ends with a reconnect.

**Residual, narrowed.** The guards are Python-level: they hold against a wrong
argument and a buggy dependency, not against hostile code executing inside the
bundle, and the process still runs as the harness's OS user. They also patch
dependency internals, so a bundle rebuild must re-verify them.

**Deliberately not done.** No new config section — `[mcp]` already governs
this, and a `[docling]` switch would be a second place to look. No entry in the
artifact-memory allowlist: a converted document is an untrusted observation,
and nothing about a parsed PDF should become a memory without the same
distillation discipline every other source gets.

## Qwen3.6-27B stays the generation model; Muse-Glimmer was evaluated and reverted (2026-08-10)

Operator decision, on the latency measurement below. Muse-Glimmer-30B was made
to work — the entry beneath this one records the llama.cpp patch that got it
producing constrained output — and then measured against the model it replaced:

| Model | Same goal, same 5 steps and 2 tool calls |
|---|---:|
| Muse-Glimmer-30B | 5m04s |
| Qwen3.6-27B | 42s |

The cause is structural rather than tuning. That task was ~15 model calls of
~700 generated tokens each, nearly all reasoning; generation runs 38–59 tok/s
with draft acceptance 0.376, so the GPU is not the constraint. The knock-on was
that `[chat] inline_task_wait_s = 45` expired on essentially every
chat-originated task, and control decisions were visibly worse — a greeting was
answered with `start_task`.

`reasoning_strength` (the template variable, default `'high'`) was measured as
the obvious lever: `low` ran the real plan prompt 3.9× faster — 13.4s against
52.7s, 511 tokens against 2633 — and produced the identical plan. It was not
adopted, because Qwen is faster still with no reasoning cost at all. The full
table is in `build_history/operations/MODEL_EVALUATION_MUSE_2026-08-10.md`,
and it is the first thing to try if this model is revisited.

**What is kept, deliberately.** `llama-muse.service` and `/root/run-muse.sh`
are installed but disabled, `Conflicts=llama-gen.service`. The llama.cpp patch
stays applied in the working tree: it touches only the Muse Glimmer handler and
cannot affect Qwen, so the binary serving Qwen today is the patched build.
`[llm] reasoning_headroom_tokens` returns to 0. Switching back is three steps,
listed in §6 of that record.

## The generation model was moved to Muse-Glimmer-30B, on a patched llama.cpp (2026-08-10)

**Superseded the same day by the entry above — Muse was reverted on latency.**
The patch and the reasoning below remain accurate and are what a future switch
would rely on.


Operator direction, after the structured-output outage earlier the same day:
*"I want to use the muse model though."* The blocker was not configuration.
llama.cpp b10356 routes this model's template to a dedicated handler
(`common/chat.cpp:common_chat_params_init_muse_glimmer`) that decides
constraint with one line — `include_grammar = has_tools && tool_choice !=
NONE` — and never reads `inputs.json_schema`. Nous sends a schema and no tools,
so no grammar was built and structured calls returned prose. No server flag
reaches that.

**Rejected: overriding the chat template.** `--chat-template chatml` does
restore grammars, and structured calls became clean and cheap (a valid plan in
246 tokens, no reasoning at all). It fails on the plain path: prompted outside
its native format the model emits its own channel markup as literal text, so a
chat reply came back as `to=self<|message|>` followed by raw chain-of-thought.
Nous ends every chat turn with a plain call, so this was disqualifying.

**Adopted: a local llama.cpp patch**, kept at
`deploy/patches/llama.cpp-muse-glimmer-response-format.patch` and re-applied
after any llama.cpp update. It ports `response_format` support from the GPT-OSS
handler, which is the same shape of channel format: derive
`has_response_format` from `inputs.json_schema`, fold it into
`include_grammar`, bind the final `to=user<|message|>` channel to the schema,
resolve its refs, and make the grammar non-lazy when a schema is required.
Reasoning is untouched — the rule is `zero_or_more(start + analysis) + start +
response_format`, so the model still thinks on `to=self` turns and only the
final message is constrained. Verified: the one-document probe returns exactly
that document with reasoning intact and separated into `reasoning_content`.

`[llm] reasoning_headroom_tokens` moves to **4096**, the value measured the
same day; at 900 the plan cap is still consumed entirely by reasoning. The
server is now `llama-muse.service` (`/root/run-muse.sh`), which `Conflicts=`
with `llama-gen.service` because both bind :11235 and both want the whole GPU.
`llama-gen.service` is disabled but intact, and reverting is: enable it,
disable this one, set the headroom back to 0.

**Two costs accepted, both the model's and neither fixable here.** A
chat-originated task ran 5m04s against Qwen's 41s on the same goal, because
every structured call now reasons first — which makes `[chat]
inline_task_wait_s = 45` almost always expire into its fallback sentence.
And its control decisions are worse: "Hey Nous, good afternoon!" was answered
with `start_task`, and the resulting task made an `mcp.exa.get_contents` call
before being cancelled by hand. "thanks!" still answers directly. Neither is a
harness defect; both are reasons to reconsider the model rather than the
plumbing.

## Reasoning room is added to an output budget, never taken out of one (2026-08-10)

Occasioned by an outage: port 11235 was serving a model the harness was not
configured for, and every structured call failed. Full incident record in
`build_history/operations/STRUCTURED_OUTPUT_OUTAGE_2026-08-10.md`. Two things
here are decisions rather than repairs.

**`[llm] reasoning_headroom_tokens` is a new config key**, defaulting to 0. A
model that reasons before answering bills that reasoning to the same
`max_tokens` as the answer, so a cap sized for content alone is spent before
content begins — measured live, the deployed 900-token plan cap produced 900
tokens of reasoning and empty content, against a plan document of ~165 tokens.

The obvious fix, raising the existing budgets, was rejected.
`max_output_tokens_plan` is used twice: as the generation cap
(`agent/plan.py:687`) and as the `P4_TOKEN_BUDGET` limit on how long a committed
plan may be (`agent/plan.py:615`). Those are different quantities, and a budget
redefined to mean "content plus thinking" would have widened the permitted plan
length by the same multiple as a silent side effect. The headroom is therefore
added at `llm/client.py`, the one boundary every structured call crosses, so
plan, decision, control, extraction, and the relevance judge are covered by one
number while each content budget keeps the meaning it was measured with. It is
applied to the plain chat path too, where the same starvation is silent: no
exception, just a reply that stops mid-sentence.

Default 0 is load-bearing — a non-thinking deployment must emit byte-identical
requests, which is what keeps this a per-deployment switch rather than a change
to the model contract. It is 0 in `config.toml` today, since llama-gen serves
Qwen3.6 with `--chat-template-kwargs '{"enable_thinking": false}'`.

**A truncated plan is no longer reported as a schema failure.**
`agent/plan.py` caught `TruncatedOutputError` under the `StructuredOutputError`
it subclasses, collapsing a distinction the model boundary makes deliberately
(`tests/unit/` invariant 9: the remedies differ). It now records
`P0_OUTPUT_TRUNCATED` with the cap in the payload and a repair naming the only
lever the model owns, a shorter plan. No spec enumerates the plan rule ids, so
this adds to an implementation-level set and amends no stop line.

**Not decided here.** Nothing in the harness asserts which model answered or
that the grammar constraint is in force; the swap was invisible until a task
died. A startup or health probe sending a one-document schema and comparing the
response would have caught it immediately. That is a new capability and needs
its own entry before it is built.

## A chat turn waits for the task it started (2026-08-10)

Operator direction: *"the chat is still saying it starts a task instead of just
running it."* The sentence was not the model's — `originate()` returned the
literal string *"I can't do that in this turn, so I started a task for it …
Ask me again in a moment"*, and `generate_response` returned it without a
second model call. No prompt wording could have changed it.

The asynchronous shape was not a law of the architecture but a consequence of
one: `/chat` counts as an active chat for its whole life (`api/app.py:174`) and
the worker claims an `agent_step` job only when no chat is active
(`jobs/worker.py:54`), so a turn that waited on the worker would have waited on
itself. Chat-originated tasks measured 18–64 s on this deployment, so the
answer usually existed within the minute the operator was already sitting
there.

**The turn now yields the interactive gate and waits** up to
`[chat] inline_task_wait_s` (0 by default, 45 s deployed). Yielding is honest
about what the gate is for: it keeps background work from competing with an
interactive turn, and a turn blocked on a task is not competing with it. When
the task settles, its result enters as an untrusted observation — the outside
world's words — and the model phrases the answer in the round that costs. When
it does not, the turn falls back to the pre-wait sentence, so the fallback is
the behaviour that was already in production.

The turn polls the row rather than driving iterations itself. The worker's
`agent_step` branch also surfaces schedule status and initiative messages and
owns job failure and dead-job cleanup; a second driver would have had to copy
all of it and would have drifted from it.

**45 s exceeds §7's p95 ≤ 30 s** deliberately and is recorded as a deviation:
that budget governs a turn that recalls, and this turn is doing external work
the operator is waiting on either way. Neither client has a shorter timeout
(the CLI passes `llm.timeout_s = 120`; the mobile app sets none).

Two defects found by live probe and fixed before this settled, both wording or
enumeration rather than mechanism:

- `AUTO_TASK_CLAUSE` opened *"You cannot search, fetch, or act on the outside
  world inside this turn"* — true when written, false the moment an observation
  comes back. Production reported the forecast its own task had just fetched,
  prefaced with *"I cannot check live weather data directly. However, based on
  the retrieved context…"*. The clause now names both halves: start the task,
  and when its observation returns, report it as your own finding.
- The wait's "still advancing" allowlist omitted `waiting_for_tool`, the status
  a task holds for the length of every external call. The wait broke mid-search
  and answered *"the task is still running"* sixteen seconds before the
  forecast landed. Restated against `TERMINAL_STATUSES` plus the two statuses
  that mean the human is the next mover, so an unknown status defaults to
  waiting — which degrades to the fallback, not to a wrong answer.

## A task that cannot replan parks and asks, instead of dying (2026-08-09)

Operator direction, after a live weather task died on
`P5_REVISION_CHANGES_NOTHING` having twice fetched the forecast it needed. The
mechanism: the loop dispatched `mcp.exa.get_contents` twice with an identical
`arguments_hash`, so no criterion could newly be satisfied and there was
nothing for a revision to change; the model re-committed the plan in force,
P5 rejected it with a repair prompt, the model produced the same plan again,
and `plan.produce` failed the task on its second rejection
(`agent/graph.py:1462`).

The guard was working — it exists so a task does not spend `max_plan_revisions`
on unchanged plans — but the outcome it was written to prevent happened anyway:
the task died having attempted no repair, and threw away completed receipts.

**A revision that cannot be made workable now parks at `waiting_for_user`**
with a question naming what blocked it and what would help. A *first* plan that
cannot be written still fails: nothing has been earned, and a goal that cannot
be planned at all is a different problem. `tasks.park_for_guidance` follows
`route_external_ambiguity`, which already parks with its explanation in
`result`; `reply` already resumes from `waiting_for_user`, so no new state and
no second resume path. It composes with the chat task block shipped the same
day: the next chat turn reports the question rather than the operator finding a
dead task.

Two integration tests were asserting `status in TERMINAL_STATUSES` — the
mechanism, not the guarantee. Their stated property is that a model which keeps
reproducing the plan still stops and still says why, which parking preserves;
they now assert that.

**Not fixed, and separable:** why the model re-commits an identical plan at
all, and why the loop re-dispatched the same call with the same arguments. Both
are prompt-behaviour questions on a nondeterministic failure — an identical
goal completed twenty minutes earlier — so neither can be made to fail on
demand yet, and under the rule adopted the same day a prompt change is not done
until probed live.

## Chat can see the work it started (2026-08-09)

Reported from real use: chat said "Ask me for its status whenever you like",
the operator did, and it answered *"You'll need to check a weather app or
website directly."* The task had **completed**, with the Falls Church forecast
stored in `tasks.result` — core memory had even supplied the location. The
answer existed and was unreachable.

Two defects, one of them a promise:

1. **The origination reply promised a capability that did not exist.** Chat
   had no task-status tool and no task context; `CHAT_TOOLS` is eight local
   builtins, none of which read the store. That sentence is the failure class
   already tracked in `CLAUDE.md` — a message naming an alternative the system
   cannot honor.
2. **The chat turn could not see task state at all.** A follow-up about a
   running or finished task was unanswerable by construction, so the model
   degraded to a refusal — reaching for the forbidden "check a weather app"
   even with `AUTO_TASK_CLAUSE` present, because that clause governs the
   original refusal, not "you already started one".

**Augment, not repair:** the missing thing was a capability. `BUILD_SPEC.md`
§6.2 gains a `[task results]` block carrying this session's recent tasks —
goal, status, and the stored result — rendered from the durable row, never
model prose, and travelling in the user-role context message under the
2026-07-13 template rule. Budget `[context].task_results` (1200). In the
preservation order it sits above recent turns and retrieval and below core
memory: it answers the question a follow-up is usually asking, and dropping it
silently reproduces the failure that motivated it. `OWN_TASKS_CLAUSE` tells the
model these are answers it already obtained, that a running task means "not
ready yet", and never to send the operator elsewhere for something a finished
task answered. The origination sentence now promises only what the block makes
true.

A failed task's `result` is a diagnostic JSON envelope for the operator, so it
is stated in words rather than surfaced verbatim; the detail stays in
`nous status`.

**Verified live in the session that failed.** The same follow-up now returns
the forecast. Also found while probing, and *not* fixed here: a fresh weather
task failed with `plan rejected: P5_REVISION_CHANGES_…` where an identical
goal had completed twenty minutes earlier — an agent-loop plan-validator
issue, unrelated to chat, and the next thing to look at. Its side effect is
visible in this feature: given a failed prior task the model starts another
rather than reporting, which is defensible but spends the per-session cap.

## Chat tools and origination verified live; two prompt defects repaired (2026-08-09)

Deployed to peter-sys and probed against the live model. `[chat].auto_task`
moves false → true in the deployed config, with `max_tool_rounds = 3`. The
full offline suite was green at 654 and caught neither defect below; both were
found by the first live probe, which is the standing reason this project does
not accept a bare probe as evidence for a prompt change.

**Defect 1 — the prompt selected one capability when the turn had two.**
Clause selection was `if candidate_tools / elif auto_task / else`. Making the
router offer tools on every substantive turn meant the first branch always
won, so `AUTO_TASK_CLAUSE` and `NO_TOOLS_CLAUSE` were both unreachable in
production: the model was never told it could start a task, and answered "check
a weather service or app" — verbatim the sentence `NO_TOOLS_CLAUSE` exists to
prevent. Repaired by composing a clause per capability present rather than
selecting one, pinned by a test written red first. The general lesson is now a
`CLAUDE.md` trap: capabilities compose, so prompts must too.

**Defect 2 — the model wrote tool calls as prose.** Asked the time, it
returned an ```` ```action ```` block as reply text; the audit held one event,
`turn_committed`. After the first repair single-tool turns worked, but a
two-tool request produced two ```` ```tool_use ```` blocks in prose, because
`CONTROL_SCHEMA` permits one `tool_id` per decision and offered no way to
express simultaneity. Repaired in wording, measured rather than drafted: name
the mechanism (`set action to call_tool`), name the failure mode (a written-out
call runs nothing), and state the sequencing rule — one tool per decision, you
are asked again after each result.

**The schema was deliberately not widened** to a parallel batch. The agent loop
already has a bounded parallel path; adding a second batching surface to the
chat turn to save one round is not a trade worth the drift.

Verified after both repairs: the time question answers from a real
`get_current_time` call; the weather question starts `task_df5e86eb`, which
reached `completed` having made `web_search` and `mcp.exa.get_contents` calls
through the ordinary disclosed-action path; a two-tool question answers both
correctly. Evidence and the full probe transcript:
`build_history/chat/verification/LIVE_CHAT_TOOLS_2026-08-09.md`.

**Observation for tuning, not a defect:** the two-tool turn spent all three
rounds, re-calling `get_current_time` before answering from the fallback plain
call. Correct answer, one wasted round — the first datum on whether 3 is the
right default.

## The chat turn gets a bounded tool loop, and returns the task it started (2026-08-09)

Peter chose this over building a second, ephemeral execution path for external
tools in the chat turn. Executed as the M17 pattern: `BUILD_SPEC.md` §6.1
gains one amendment covering steps 2, 6, and 7.

**Why not the ephemeral path.** It was investigated and declined on evidence,
not taste. `BUILD_SPEC_PHASE5.md` §9 already forbids `tools/call` outside a
dispatched, disclosed task action, so every MCP-backed tool was out by spec
before design started, and §0.2 keeps "autonomous egress outside a task
action" in force from the prior specs. Beyond the stop lines, the six checks
in `tools/gateway.py:_admit` are one conditional — dropping the action row
drops the disclosure record, the idempotency key, the argument binding, *and*
the confirmation gate together, since `confirmation_policy: "always"` is
enforced inside the action check. The path could therefore only ever host
`not_required` tools, policed by a third allowlist that must agree with the
registry forever. The decisive one is containment: chat currently cannot reach
external content at all, so the rule that external content enters memory only
through `ingest/containment.py` holds by construction; give chat `web_search`
and the model can quote fetched text into a reply that commits and is
extracted, with no external marking on the row.

**What was built instead.** Two changes that stay inside the architecture:

1. **A bounded tool loop.** §6.1 step 6's ONE-round limit becomes
   `[chat].max_tool_rounds` (default 3, ceiling 8). Each round appends its
   observation before the next decision, so a turn can search for what a read
   just found. The budget is enforced in `generate_response`, not described in
   the prompt — a limit the model is only told about is not a limit, and the
   test proving it goes red the moment the bound is removed. A denial is an
   observation and costs a round, matching how the agent loop treats one.
2. **The offered set widens and stops guessing.** §6.1 step 2 offered tools
   only when the message mentioned a file or path, which is why "what time is
   it" answered "I can't". The router now offers a closed set of eight local
   builtins on any non-smalltalk turn and lets the model choose. Every member
   is `side_effect_level: "none"` and `confirmation_policy: "not_required"`,
   re-proven against the registry, because a chat turn has no action row and
   an external tool in the offer would only ever produce a denial the user
   reads as breakage. Smalltalk still offers nothing, so a greeting neither
   implies a capability nor pays for a decision call.

**And the task reference.** `ChatResponse` gains an optional
`task: {task_id, goal}`, present only when the turn originated one, so a
client offers "open this task" without regexing the id out of prose. `goal` is
the user's own message — the model never authors it — so the field discloses
nothing the caller did not send. The prose still names the id for text-only
clients.

**Removed:** the router's path regex and its read/search intent split, and
with them `test_a_home_relative_path_is_a_recorded_blind_spot` — the `~/`
blind spot cost a tool offer only while offers were path-gated, and there is
now no gate for it to be a blind spot in. `test_candidate_tools_follow_stated_intent`
went too: intent no longer selects the tool.

**Cost, stated plainly.** Every substantive turn now makes a structured
control call. Most of that was already paid by chat-turn origination the same
day, which forced a control call on non-smalltalk turns regardless. What is
genuinely new is that a turn may now make up to three of them plus three tool
calls inside §7's p95 ≤ 30 s budget. Without streaming — deferred to v1.1 —
a three-round turn is silent while it runs, and that is the next thing to
measure.

## The chat turn may originate a task; the model never writes the goal (2026-08-09)

Peter directed that a chat turn start a task by itself rather than telling the
operator to ask for one. Executed as the M17 pattern: this entry is the
recorded governance change, `BUILD_SPEC.md` §6.1's chat pipeline gains the
origination step, and the closed-origination rule of design v6 §3 is amended
to admit a fourth path.

**What the amendment actually opens, and what it does not.** v6 §3 read
"origination is threefold and closed: `POST /task` (operator/API),
operator-ratified schedules firing ratified templates, and nothing else —
tasks cannot create tasks, and no event triggers exist." The two clauses after
the dash are untouched and stay closed: a task still cannot create a task, and
there is still no event trigger. What is added is a fourth *human-initiated*
path — a typed message in a chat turn — which is the same authority `POST
/task` already carries, reached without making the operator retype the
request.

**The model does not author the goal.** This is the condition that makes the
amendment safe rather than merely convenient, and it is structural: the
control schema's `start_task` action has **no goal field**. The stored goal is
the user's message verbatim. The chat context carries retrieved memories and
can carry tool observations, so a model-authored goal would be a path from
injected text to durable work with a budget; a decision-only signal is not,
because the worst an injection can achieve is starting a task on the
operator's own words. This is the `memory/answers.py` pattern applied to
origination: the model selects, the harness supplies the words.

Also in force:

- **Dormant by default.** `[chat].auto_task = false`. With it off, the turn is
  byte-identical to today, pinned by a golden test.
- **Bounded.** `[chat].auto_task_max_per_session` (default 3) caps durable work
  per conversation, so a confused model or an injection loop cannot spawn
  without limit. At the cap the turn explains rather than originating.
- **No new authority.** The task's own gates are untouched: external writes
  still require confirmation and still park, disclosure still renders from the
  durable record, budgets are unchanged. Origination is the only thing added.
- **Never silent.** Origination emits `chat_task_originated` and the reply
  naming the task is rendered by code from the durable row, never model prose.
- **Closure is still enforced, with one more permitted caller.**
  `test_task_origination_is_a_closed_surface` gains
  `harness/api/routers/chat.py` and keeps failing on any other new caller.

**Known failure mode, accepted.** Task creation and the §5.1 turn commit are
separate transactions and must stay so. A commit that loses the optimistic
race after a task was created leaves a real task with no transcript turn: it
is durable, visible in `/tasks`, and never silent, and a retry is bounded by
the per-session cap. Creating the task inside the turn commit would extend one
of the three transaction contracts, which is the worse trade.

**What this does not do.** It does not put external tools in the chat turn.
`tools/gateway.py` still admits an external call only against a dispatched
action with a disclosure row, and `actions.task_id` is `NOT NULL`, so "what's
the weather?" is answered by the task this turn starts, not inline in the
turn. Synchronous chat never waits on the agent loop.

## Originated messages deliver over the reminder relay, with content (2026-08-09)

Operator direction, executed as the M17 pattern: the normative text is
`BUILD_SPEC_PHASE11.md` §0.2 and §9 and `BUILD_SPEC_MOBILE.md` §0.2 item 4
and §9, and this entry is the ratification. The implementation is in the
`nous-reminders` submodule: `HarnessNoticeSource` now selects
`message_delivered` events alongside `scheduled_task_notice`, joins
`originated_messages` for the body, and enqueues it under a new
`nous.originated_message` event name.

**Two stop lines move, both narrowly, and each in its own spec's §0.2.**
Phase 11 §9's "any outbound third-party channel" and "New egress hosts or
providers for delivery" are amended to permit the *existing* reminder relay —
no new host, no new provider, no new recipient, and origination still only
from a dispatched action of a ratified class. Mobile §9's "content-free
nudges ride the existing reminder relay only" is narrowed to the transport
rather than the payload; the push-notification-SDK prohibition and the
single-transport rule are untouched. Phase 11 was already amending a prior
spec's stop line in its §0.2, so the shape is precedented.

**The disclosure, stated rather than buried.** The live adapter runs
`NTFY_SERVER=https://ntfy.sh` with `NTFY_PRIVATE_MODE=false`, so
`PushWorker._message` sends `entry.title` — for this path, the message body,
up to 16 KiB — in plaintext to a third-party server. Reminder titles already
travel that way; what changes is the payload class, from short user-authored
titles to composed narrative about the operator's tasks and mail. This was
put to the operator with the alternative (`NTFY_PRIVATE_MODE=true`, which
makes every push "You have a reminder due now." and leaves content readable
only from the inbox) and the content-carrying option was chosen deliberately.
The switch remains the whole control: flipping it reverts delivery to a
content-free nudge with no code change.

**What was not ratified.** No second transport, no APNs/FCM SDK, no
additional egress host, no recipient but the operator, no unratified class
gaining a delivery path, and no change to quiet hours or budgets.
`parked_action_reminder` remains the only ratified class, so it is the only
thing that can reach this path today.

Not deployed by this entry: the adapter container needs a rebuild before any
of it runs. Adapter suite 51/51 green at the committed revision.

## The no-tools refusal names the task route (2026-08-09)

`BUILD_SPEC.md` §6.2's no-tools clause is amended a second time. The
2026-07-13 amendment stopped the model from simulating actions it could not
take; what it left behind was a refusal that named no legal alternative, and
that closed the loop the wrong way. Asked about the weather from the phone,
Nous said it could not search the internet. Correct — §6.1 step 2 offers tools
only when the message references a file or path — and useless, because a
durable task reaches `web_search` and nothing in the refusal said so.

The 2026-07-13 entry ends "external search with Phase 4; until then the honest
answer is a refusal, not theater." Phase 4 shipped external search. The clause
was never revisited, so a refusal written for a system with no search survived
into a system that has one and uses it 71 times.

**What the clause now does.** It still demands a plain refusal and still
forbids describing or simulating an action — that half is unchanged and is now
pinned by test rather than by the spec alone. Added: the task route is named
up front, the live/real-time categories are named explicitly, and pointing the
user at a website or app is forbidden.

**What it MUST NOT do.** It must not offer to start the task. Origination
stays the human's under design-doc v6 §3's closed threefold rule, and the chat
path has no route to `POST /task` — a model that says "I'll make that a task"
has promised something the runtime cannot deliver, the same defect class as
the simulated `Action:` blocks the first amendment removed.

**The wording was measured, and the first two attempts failed.** Appending the
alternative as a trailing permission changed nothing: the deployed build still
answered "check a reliable weather service or app". A bare imperative fixed
that and broke the other half — "Would you like me to set that up for you?",
the offer this path cannot honor. Leading with the capability and naming both
failure modes held.

**And the first probe lied, which is the part worth keeping.** It assembled
without core memory or retrieval, so it passed the weather question while
production still failed it — the live reply said "check a weather service or
app *on your iPhone*", which is core memory talking. Re-probed against the
real context, the model's "I cannot provide real-time information" script
turned out to need the categories named: weather, news, prices, page state.
That took real-time violations from 2 of 4 to 1 of 4, and the survivor is the
model answering from retrieved memory rather than refusing — different
behavior, not this failure. Live through `POST /chat`, the original question
now names the task route 3 for 3. **Probe prompts against a context carrying
core memory and retrieval, or the probe is easier than production.**

`tests/unit/test_context.py` pins the properties (plain refusal preserved,
alternative named, no offer to take it, no redirect elsewhere, real-time
categories named) rather than the prose, which stays the spec's to own. Not
taken: widening `router/rules.py` to offer `web_search` on chat turns — that
contradicts §6.1 step 2 and puts an `external`, credential-required tool on a
read-only path; it needs the M17 pattern and evidence, not a convenience edit.
Also not taken: an infrastructure-side guarantee by post-processing model
output. Prompts stay probabilistic, and that is a larger change than this.

## MB7: the app may originate tasks (2026-08-09)

Peter asked Nous about the weather from the phone and was told it could not
search. The answer was correct: chat turns are offered tools only when the
message references a file or path (`BUILD_SPEC.md:338`,
`harness/router/rules.py:92-104`), so `web_search` — registered, healthy, 71
completions — is reachable only from the agent loop, and therefore only from a
durable task. The phone could list, open, confirm, and cancel tasks but not
create one, so the only path to any tool was unreachable from the device.

**This is not a stop-line amendment and §0.2 is untouched.** `POST /task` is
already companion-yes in §5.1's normative table and already in
`COMPANION_ROUTES`; the harness gains no code, no route, and no config change.
Design-doc v6 §3's threefold origination rule is unchanged — this is the
existing operator/API path reached from a different client, which is what §0's
ground rules already say ("app task creation is the existing operator/API
path").

**One deviation, from §1 rather than from §5.1.** §1's enumeration of the app
reads "task list/detail/cancel" and omits creation, while §5.1 classes the
route companion-yes and §0 presupposes the app creates tasks. Read together,
§1's list is the incomplete text and the normative table governs. Recorded
here rather than amended into the spec: the enumeration is descriptive, and no
MUST changes either way.

**What was declined.** Offering `web_search` on chat turns — it contradicts
`BUILD_SPEC.md:338` and would put a `side_effect_level: "external"`,
`credential_required` tool on a path that today offers read-only tools only.
That needs the M17 pattern and evidence, not a convenience edit. Also declined:
a client-generated idempotency key on creation, which would be the first half
of the retry machinery §9 forbids. A creation whose response is lost leaves a
task the phone did not see; the list reconciles it and the duplicate is
cancellable.

Still open, and separate: the refusal itself does not name the legal
alternative — `NO_TOOLS_CLAUSE` tells the model to say plainly that it cannot
act, but not that a task can. That is a change to spec-verbatim prompt text
(`BUILD_SPEC` §6.2) and is not taken here.

## MB6: pairing removed, conversation sessions permitted, interface rebuilt (2026-08-09)

Peter directed three changes to the mobile interface: remove the pairing
requirement, replace push-to-talk with a one-tap persistent voice conversation,
and rebuild the interface to production quality. Two of the three cross stop
lines this spec owns, so they are executed as the M17 pattern:
`BUILD_SPEC_MOBILE.md` carries the normative text and this entry is the
ratification. §0.2 is no longer "None."

**§0.2 now names three amendments, all to this spec's own §9, and nothing
else.** Auto-send and TTS autoplay become legal inside a conversation session
and remain illegal everywhere else; always-on capture is *narrowed* rather than
lifted — the microphone opens inside a session the human entered and can leave
in one tap, and a wake word stays out entirely. No stop line of any other
ratified spec moves. The Phase 9 and 11 postures are untouched.

**Why the loop is buildable at all.** §5.4's decoupling exists so a
misrecognition is caught before it becomes a committed instruction, and the
review step is what the loop deletes. Two things carry that weight instead: the
sent transcript renders verbatim as the user turn, so an error is visible in
the conversation rather than silent (§6.5a); and §9's line on speech as a
confirmation input is unamended, so the worst a misheard sentence produces is a
wrong chat turn, never an external write. The loop reaches `POST /chat`,
`/voice/transcribe`, and `/voice/speak`, and the app enforces that by *typing*
the conversation client to those three methods — a confirm path is not
forbidden there, it is absent.

**Pairing: what actually changed.** The pairing screen and the device
credential store are removed; the origin and companion token are compiled into
the build from the environment (§4). The token class did not change and §5.1's
route table did not change — the phone still holds a companion credential and
management surfaces still answer it with 404. The recorded tailscale-serve
bypass stays closed: `require_bearer = "always"` and the bearer dependency in
`api/dependencies.py` are untouched, and the harness gained no code in this
work at all beyond the provisioning CLI's new output.

**Removals, not repairs.** `src/auth/storage.ts`, `src/components/PairScreen.tsx`,
the `unpaired`/`paired` states of the auth machine, the sign-out path, and the
`expo-secure-store` dependency are deleted. An enclave copy of bytes that are
already in the bundle protects nothing and would be a second credential source
to keep consistent; §9 now forbids one explicitly.

**Costs accepted.** The bundle contains a secret, so EAS and App Store
distribution stop being posture and become load-bearing exclusions — both were
already stop lines and their reasons are now hardened in place. Rotation
becomes a rebuild rather than a re-scan, which is worse for revocation speed
and was Peter's call against a pairing flow that had already produced one
"this device is no longer paired" incident from an env var that was edited but
never reloaded into the container.

**App dependencies added**, recorded here and in the app repo's `DECISIONS.md`
as §2 requires: `@expo/vector-icons` and `expo-haptics`, both first-party Expo
packages with locally bundled assets and no network destination, so §6.7 is
unaffected. Animation uses React Native's core `Animated` — no animation
library. Harness dependency additions: none.

**Verification owed and taken.** The conversation machine and the silence
detector are pure modules with unit tests (empty transcript never sends, the
per-utterance cap fires, any failure ends the session with its reason,
backgrounding cancels capture and discards the clip). §6.4's inert rendering
stays pinned by test across the visual rebuild. The harness suite is unchanged
and must stay green; the live ceremony items in MB5/MB6 remain owed against the
physical phone.

## Voice I/O ratified into the mobile spec: Piper, whisper `small`, mobile only (2026-08-08)

Peter directed that speech-to-text and text-to-speech be built, on the mobile
interface and not the CLI. Executed as the M17 pattern:
`BUILD_SPEC_MOBILE.md` now carries the normative text — §4 the `[voice]`
config, §5.4 the endpoint contract, §9 four new stop lines — and
`DESIGN_VOICE_IO.md` remains rationale, its "draft — no authority" status
lifted. `CLAUDE.md` carries the posture update. This entry is the
ratification the design's §1 reserved to the operator.

`DESIGN_VOICE_IO.md` §8 is closed:

- **Q1 TTS engine: Piper.** A stdlib-only HTTP wrapper in `deploy/voice/`, in
  the `servers/*_bridge.py` style. Kokoro's better prosody was declined
  against a Python dependency stack on peter-sys outside the harness
  allowlist — host-side, so it would amend no hard rule, but a second runtime
  to maintain for an interface whose job is to be understood, not admired.
- **Q3 Whisper model: `small`.** Revisited against measured error rate rather
  than guessed at now. `medium` was declined for today: the 3090 has 3301 MiB
  free with `llama-gen` resident, making it a trade against generation
  headroom rather than a free upgrade.
- **Q4 CLI voice: no.** The CLI stays keyboard-first and gains no audio path.
  Capture and playback exist on exactly one surface, so the mandatory review
  step has one implementation to get right.
- **Q2 transcript review: already closed by ratified text.** With mobile as
  the only client, §9's existing auto-send stop line binds it. Not a
  preference this entry could have set.

**Why the stop lines went into a spec rather than staying here.** The design
writes its retention and no-vocal-confirmation rules as MUSTs, but it sits at
the authority order's rationale level, where MUSTs have no force — it loses
every conflict with a ratified spec. Restating them in this entry was the
cheaper option and was declined: a future reader looking for what must never
happen reads §9, not a DECISIONS entry from months ago. Four rules are now
stop lines: no raw audio persisted anywhere, no code path treating recognized
speech as a confirmation input, no wake word or always-on capture, no cloud
speech API in either direction.

`BUILD_SPEC_MOBILE.md` was the right home despite two of the four constraining
the *harness*: that spec already governs harness code — MB1 (auth hardening)
and MB2 (`GET /sessions`) are both harness milestones — and voice is now
mobile-interface scope by the Q4 decision above.

**§0.2 is unchanged and still reads "None."** Adding stop lines tightens; it
amends nothing. Nothing forbidden yesterday is permitted today.

**What this authorizes.** The two routes, the `[voice]` config defaulting to
`enabled = false`, `deploy/voice/` with the Piper wrapper and both systemd
units, and adding `/voice/*` to `api/dependencies.py:COMPANION_ROUTES` — which
§5.1's table already sanctioned "when built". MB5's voice items activate once
the endpoints exist; the endpoints come first.

**What it does not touch.** No tool, no registry entry, no origination path,
no schema change, no harness dependency, no `[egress]` amendment — the
engines are external processes like `llama-gen`, and `[egress]` governs tool
egress. `expo-av` is already inside §2's app allowlist, so MB5 adds no app
dependency either. The offline-test rule extends unchanged.

**Risk accepted, not solved.** STT cannot authenticate a speaker: anyone
talking near an unlocked phone is, to nous, the operator. Mitigations are
client-side — push-to-talk, app lock — plus the non-vocal-confirmation stop
line. Owed a `RISKS.md` row.

**Verification owed.** Offline and tests-first: both routes against
`httpx.MockTransport` fakes; 409 when disabled; caps enforced and rejected
rather than truncated; engine timeout and error mapping; an M13-style scan
proving no audio bytes or transcript text reach the DB, events, or logs after
a transcribe that was never sent; full suite green with no engine configured.
Live, under `build_history/interfaces/voice/LIVE_VOICE_IO.md`: both units
deployed, a spoken request transcribed, corrected, sent through `/chat`,
answered, synthesized; latency for a 10-second utterance; one over-cap clip
rejected.

## The planner is told what shape a tool's receipts actually have (2026-08-08)

Operator direction after the latency review ranked the dead evidence path as the
worst driver of slow, failing tasks: 14 of 98 between 2026-07-25 and 08-08,
median 170s against 43s, half failing against a quarter overall, 54 refusals.
Every wrong path was a guess at a field name — `mcp_result.event_id` where the
tool returns `mcp_result.event`, `mcp_result.events` where it returns `results`,
`output.body.status_code` where it is `output.status_code` — and in every case
the correct spelling was already sitting in a stored receipt.

**The four questions.**

1. *What new thing can the system do?* A planning call sees, per callable tool,
   the evidence paths that tool has actually produced before.
2. *What must never happen?* No receipt **value** may be projected — a value is
   where page bodies, credentials and injected instructions live. No key
   segment outside a bounded identifier spelling, and none the secret detector
   flags, may render; such a segment is dropped whole, never sanitised into
   something that still reads as text. The block must never join the leading
   system message, the one region the execution contract treats as
   authoritative. It confers no authority: the callable set is unchanged and
   `tools/gateway.py` still decides. And it must not read as a closed set,
   because a tool may return a field absent from its history.
3. *Which tests prove it?* `tests/security/test_receipt_shape_offer.py`, three
   functions under new directory invariant 10, driving a hostile payload
   through the real store into a real assembled prompt.
4. *How does it recover?* A tool with no successful receipt is offered nothing.
   Silence is correct for a newly registered tool; inventing a shape would
   manufacture the very defect this prevents.

**Reuse, not a second projection.** It is built on `resolvable_paths`, which the
dead-path refusal already uses, so there is one hardened definition of what a
receipt path may look like. Writing the adversarial test found a real gap in
that shared primitive: `_PATH_SEGMENT` was unbounded in length, so a
credential-shaped key (`key-AKIA…-suffix`) passed the charset test intact and
would have reached the prompt. Segments are now bounded to 40 characters and
screened by the secret detector. **That hole predates this change** — the
refusal path has been rendering server-chosen key names since the dead-path
repair — so this closes an existing exposure as well as guarding the new one.

Rejected alternative: reject a dead path at commit and name the observed set,
the `P2_VALIDATOR_REGISTERED` pattern. It keeps untrusted keys off the happy
path, but it only catches the guess after a whole planning call has been spent,
and it would falsely reject a tool returning a genuinely new field.

Measured on the live model against real observed shapes, twice: dead paths fell
from 4 to 2 and from 3 to 1 across six goals. Cost is 608 tokens on planning
calls only — not on every iteration — against tasks that otherwise run 4× longer
and fail half the time. Amends `BUILD_SPEC_PHASE3.md` §6.2.

## Callable tool schemas are per-turn content (2026-08-08)

The last of the three prefill faults found by the same measurement, and the
largest single source of wasted work: 46 of 151 logged requests were **fully**
cold — no reuse at all — burning 239s of the 507s total prefill.

`graph.py` passes `registry.schemas(step.tools)`, the active step's tools, into
the leading system message, and `plan.py` passes the goal-wide allowlist there.
So message 0 changed at every step transition and again at every planning call,
and a change inside message 0 invalidates the entire cached prompt — no amount
of cache RAM helps, because there is no shared prefix left to find. The window
held 14 `plan_committed`, 8 `plan_revised` and 29 activated steps: 51 distinct
leading-block shapes against 46 observed cold requests.

**Moved, not relaxed.** The considered alternative was putting the full
registry schemas in the cached prefix and naming only the step-allowed subset
at the tail. That was rejected: it would have traded a deliberate prompt-level
guard for cache reuse. Keeping the callable set step-scoped and moving the
*block* out of the cached prefix gets the same reuse and changes no authority
at all. `tools/gateway.py:190` was already the enforcement boundary and is
untouched.

Measured across one step transition: 14.6% reuse before, 75.4% after; 1.77s to
0.84s on a 2.1k fixture, and live those transitions were full cold prefills
averaging ~5.2s.

**Verified behavior-neutral before landing**, which the planning-rules entry
below made non-optional: six decision fixtures spanning search, fetch,
calendar read, calendar write and file read, run through both shapes, produced
identical decisions — no out-of-step tool call, no invalid decision. The
distinction that explains both results: **tool schemas are reference data the
model looks things up in, and reference data may move; the planning rules are
instructions, and position is part of how an instruction works.**

## The planning rules stay in the trailing instruction (2026-08-08)

Tried and reverted the same day, recorded so it is not retried from theory.

Every rule in `build_plan_instruction` is static per allowlist, and after the
context reordering below it became the only large block left behind the
volatile boundary — measured at 4934 tokens re-prefilled per planning call
against 516 once hoisted into the cached system block, about 3.4s each. On
prefill arithmetic alone it was the largest remaining win.

**It lost on model behavior.** Over 12 real goals against the deployed model,
the same rules and the same schema produced 29 plan steps hoisted against 19
trailing, reproducibly across runs, with zero rule violations either way; a
middle variant leaving only the execution-efficiency rule in the tail gave 24.
Position is part of how these rules work. An extra plan step costs a decision
call — 8–14s — so roughly 0.83 extra steps per task outweighs ~5.8s of prefill
saved per task, and it spends `max_steps`, which is already a live cause of
task death.

The generalisation worth keeping: **prompt-composition changes are model
behavior changes and cannot be judged on token accounting.** The reordering
below was safe because it moved only machine-read state and left every
instruction in place; this one moved instructions and changed the plans.

`assemble_agent_context` keeps no parameter for it and the rejected shape left
no branch behind. The two tests that assert these rules reach the planner now
read the whole assembled prompt rather than one message, so where the rules
ride stays an implementation choice and neither test had to change.

A behavior-neutral route to the same saving remains open: this model is
hybrid-recurrent, so llama.cpp rewinds only to a saved context checkpoint, and
finer checkpoint spacing would cut the same re-prefill without touching the
prompt. It needs host memory this box does not have — see the analysis record.

## Agent context blocks are ordered by rate of change (2026-08-08)

Found by measuring planner latency. On the live deployment 65% of all model
time was prefill, at 30% median KV-cache reuse, and the cause was placement:
`[TASK STATE]` sat at message index 1 carrying `task.status`,
`budget_remaining`, and each step's `status`. Those change after every tool
call and every step completion, so the shared prefix broke in front of
prior-task context, retrieved memory, and the entire observation stack — up to
~12k tokens of receipts re-read on nearly every call. Revisions cost 19.6s
median against 9.1s for a first plan for exactly this reason.

The rule was already written down twice — `tests/unit/CLAUDE.md` invariant 4,
and the 2026-07-31 repair that moved the clock out of the system message for
the same reason, measured then at 0.58s warm against 5.7s cold. Neither was
ever asserted for the agent context, and the agent context violated it.

**Split rather than relocate.** The goal and the plan's shape hold for the life
of a plan and stay in the cached prefix; status and budgets move to a
`[TASK PROGRESS]` block beside the instant at the tail. Moving all of
`[TASK STATE]` was considered and rejected on measurement, not on scope: the
full block is 196 tokens median against 23 for its volatile subset (167 live
plans), so relocating it would have parked ~200 tokens of static plan text in
the volatile region on every call. Splitting is both the cheaper shape and the
narrower amendment to §6.2, which requires the plan/step block not be
truncated.

The active step is still named in the instruction by `active_step_hint`, never
inferred from step status, so nothing read the moved fields positionally.

Verified against the live server on a real assembled context: 3749 tokens
re-prefilled in 3.26s before, 516 in 0.72s after — 88% reuse, 2.54s saved per
iteration on a 4.3k-token context, and proportionally more at the live p90 of
8k. Amends `BUILD_SPEC_PHASE3.md` §6.2.

## The plan grammar carries the criterion rule, not just the validator (2026-08-08)

From a measurement of why the planner is slow, not from a failure report. Over
98 tasks since 2026-07-25 the planner spent ~46 minutes across 202 model calls,
and 35 of those were retries after a rejected plan. Sixteen were
`P2_EVIDENCE_REQUIRED`: an `observational` criterion with no `evidence` string.

`PLAN_SCHEMA` spelled `validator` and `evidence` as optional members of one
criterion object while plan-commit validation rule 2 required each of them for
its class. So the minimal criterion the grammar permitted was one commit could
only reject, and the remedy was a second full planning call — ~10s each, to
report a shape the grammar could have refused to generate.

**Repaired by narrowing the schema, not by repairing the plan after the fact.**
The criterion becomes a `oneOf` over three branches, each pinning `verification`
to a `const` and requiring the field that class needs. The alternative
considered and rejected was a deterministic fixup beside `augment_fetch_steps`,
defaulting a missing evidence path to `latest.ok`: it would have removed the
same 16 retries while silently converting a criterion that meant to check a
field into a bare success check — the failure mode CLAUDE.md already records as
a flag that can never fire. Narrowing what may be emitted removes the shape;
repairing it after the fact would have preserved it under a weaker meaning.

**Commit still checks all three classes.** The grammar is enforced by
llama.cpp, which this project does not own, so it is prevention and never the
enforcement boundary — `validate_plan` is unchanged. The two artifacts are now
held together by a closure test that derives the minimal criterion each schema
branch permits and requires commit to accept every one, so a branch added later
cannot drift from the validator.

Verified against the live server: the constrained grammar compiles under
`response_format json_schema` with `strict: true`, and a real planning call
returned a three-step plan whose every criterion carried its class's field.
Amends `BUILD_SPEC_PHASE3.md` §6.3, which spelled both fields optional.

## MCP tools may be ratified parallel-safe, one tool at a time (2026-08-08)

Operator direction after the 2026-08-08 review of why the parallel-read path
had run five times in three weeks: every search-and-fetch step routes through
`mcp.exa.*`, and `registry.py` refused parallel eligibility to every MCP tool
outright ("parallel MCP tools are not ratified").

**Phase 5 §9 is not amended and must not be.** Its stop line — *"automatic
policy relaxation from server-provided annotations, descriptions, or any other
server-supplied content"* — forbids deriving parallel eligibility from
`readOnlyHint`. `harness/mcp/client.py` captures a server's `annotations` into
the discovery record and `manager.py` reads none of them for policy; that stays
true, and a test now asserts it rather than leaving it to inspection. What is
ratified here is an **operator assertion**, which is not server-supplied
content.

The gap that made the blanket refusal correct is real and unchanged:
`manager.py` registers every MCP tool at `side_effect_level="external"`, reads
included, so the system has no read/write signal of its own to key on. The
operator supplies the one it cannot derive.

**Eligibility requires three separate operator acts and survives none of
them being stale.** `mcp_tool_policies` gains `parallel_safe` (migration
`0020`), settable only through `mcp policy <server> <tool> --parallel-safe`.
The manager grants `ToolSpec.parallel_safe` only when the policy sets it *and*
`acked_snapshot_sha256` equals the tool's current snapshot. So the operator
must relax confirmation, assert parallel safety, and acknowledge the exact
schema — and `apply_discovery` already reverts the whole policy row and clears
the acknowledgment on drift, so a tool that changes shape loses concurrency
with everything else it was granted. There is no second allowlist to drift
against: the registry keeps its existing unsafe-combination check, and because
an MCP tool with no policy defaults to `confirmation_policy: "always"`, that
check alone already makes an unratified MCP tool structurally ineligible.

This amends `BUILD_SPEC_PHASE3.md` §5.1 only — the parallel dispatch
contract's eligibility, previously builtin-only. Batch members still carry no
confirmation, no intent hash, and no prior state; width stays two to four; and
Phase 5 §9 keeps every clause, including that no tool, prompt, memory, or
context content can name or configure a policy. Nothing here is model-reachable: `mcp policy` is an operator HTTP CLI behind
the operator bearer token, and `/mcp/*` is absent from `COMPANION_ROUTES`, so
companion tokens get a 404 identical to a nonexistent route. No tool-execution
context can reach it, which is the Phase 5 §9 clause that no tool, prompt,
memory, or context content may configure a policy.

**Not yet done:** no tool has been ratified. Turning this on for
`mcp.exa.search` and `mcp.exa.get_contents` is a further operator act, and
`mcp.exa.get_contents` needs `--confirmation not_required` first, which is its
own decision about an external call running unattended.

## Two duplicated mechanisms retired from the agent store (2026-08-07)

An overengineering review of the tree, measured against the live database on
peter-sys rather than against the source alone. Two findings were mechanisms
that should not exist, not mechanisms that were wrong; both are removed rather
than corrected, and both amend `BUILD_SPEC_PHASE3.md` at MUST level, ratified
by the operator before any code was written.

**The `checkpoints` table is gone (migration `0019`).** It was the
pre-LangGraph resumption record. Migration `0014` made `graph_checkpoints` the
durable orchestration snapshot and `agent/recover.py` has reconciled from
`tasks.pending_action_id` and the action rows ever since — but the old table
kept being written from about a dozen sites *inside* the §5.1 transaction
contracts. On peter-sys it had reached 886 rows and 886 `checkpoint_written`
events, the third-largest event class in the audit log, and nothing had ever
read one: `get_checkpoint` was reachable only from `task_detail`, whose
`checkpoint` key no client consumed. `0014`'s own comment had already named it
"the write-only task audit trail" without drawing the conclusion. Removed with
it: `tasks.checkpoint_id`, the `checkpoint_written` event type, the
`checkpoint_every_read_steps` budget, and the `side_effect` flag threaded
through `complete_action`/`complete_action_batch`, which existed only to
decide whether to write a checkpoint. Historical `checkpoint_written` rows stay
in `events`: it is an append-only audit record, and rewriting history to match
a schema change would be the larger fault.

**One dispatch contract and one completion contract, over width.** The
2026-07-27 parallel-read amendment added `dispatch_action_batch` and
`complete_action_batch` beside `dispatch_action` and `complete_action` — two
implementations of one guarantee, each re-deriving the same spend arithmetic,
pending-action pointer, replay check, and audit events. In three weeks of live
use the batch path ran five times, ten member actions, none in the last week,
against roughly 800 lines carrying its own migration and recovery branch. They
are now `_dispatch` and `_settle_actions`, with the public names as width
adapters. Width governs what a dispatch may *carry* — confirmation authority,
a write's prior-state capture, the standing-grant path — never how it settles,
and a width-one batch keeps the confirmation gate the old batch contract
refused outright. Two behaviors were unified rather than preserved: the
tool-call budget check now applies at every width (a no-op at width one, where
`budget_failure` already prevents the overrun it guards), and the
`action_completed` payload carries batch identity whenever the row has one.

**What this does not change.** The three Phase 1–2 transaction contracts, the
crash-at-every-boundary requirement, and "resumption produces no duplicate
actions" — still proven by the idempotency-key audit, which never depended on
a checkpoint row. `graph_checkpoints` is untouched and remains the resumption
mechanism; its zero row count on peter-sys is correct, since threads are
deleted at completion.

**Also retired: seven phase-gate report generators** (`agent_gates`, `gates`,
`ingest_gates`, `lifecycle_gates`, `mcp_gates`, `schedule_gates`,
`grant_gates`, ~1,200 lines). Each produced its gate's report once; those
reports are the archived posture records in `docs/gates/`, and no test
imported any of the modules. `external_gates` and `initiative_gates` stay
because `tests/observability/` and `tests/store/` import functions from them.
The cost is accepted deliberately: an archived gate report can no longer be
regenerated in place. That is the right trade for a gate that has already been
decided, and a future phase gate writes its generator against its own
criteria. Their scenario fixtures under `tests/fixtures/` are left in place —
`build_history` records cite them as the inputs that were measured.

## The observation cap sheds whole results before it cuts text (2026-08-07)

Prompted by Prime Intellect's Prime Agent write-up, whose one portable claim
for us is that an agent should compute over a large result rather than read a
prefix of it. Their mechanism — a persistent IPython kernel as the only tool —
is not adoptable here at any size: a REPL is a universal tool, and the moment
one exists `tools/gateway.py`'s `_admit`, confirmation, idempotency, receipts,
and deny-by-default egress all have a bypass. The observation cap is where the
same economics apply without touching the execution boundary.

`cap_output` replaced any over-limit output with `{"preview": "<the first N
characters of the JSON text>"}`. Since `normalized.output` *is* the receipt's
`output`, that is the last gate before a tool result becomes both
model-visible and citable, and the preview destroyed the shape both need: the
body parses as nothing, the final item is severed mid-token, and every
`latest.output.<field>` path into it goes dead — the dead-evidence failure
`P2_EVIDENCE_PATH` and `_unresolved_evidence_detail` exist to answer, arriving
by way of a result that was merely large.

**The cap now drops whole results first.** Survivors are unaltered, the loss is
stated as `items_omitted` rather than left for `truncated` to imply, and the
text preview remains the fallback for a shape with no item small enough to
keep. The width is chosen by measuring each candidate, so the output is bounded
whether or not size rises monotonically with the item count; zero items fitting
falls through to the preview. This is deterministic and closed — it only ever
drops whole items and adds a count, never reshapes, summarizes, or consults a
model — so it is not the LLM-backed projector the artifact-memory rule reserves
for a decision of its own.

Both readers of a results list now share `_results_container`. `cap_output`
drops the items that do not fit and `drop_redacted_results` drops the items
that hit the detector; a shape only one of them recognized would be scrubbed
but not projected, or the reverse, which is the two-allowlist drift the repo
already warns about one file over.

**The scrub-before-cap order is now load-bearing, and asserted.** The cap used
to cut its input to a text prefix, so content past the cutoff fell away
whatever it was — incidentally, never by design. Keeping whole items means the
density cutoff is the only thing that still sees the tail, and it is what fails
a mostly-secret body closed. Scrub second and the hits living past the cutoff
go uncounted, so such a body arrives mostly-scrubbed and looks clean. The
module docstring has always claimed this ordering; nothing asserted it, because
`cap_output` and `normalize` had no test anywhere. The new test fails when the
two are swapped, which was verified by swapping them.

Nothing was removed. Tests: `tests/unit/` invariant 11, added with this change.

## A revision that changes nothing is refused, not charged (2026-08-07)

`commit_plan(revision=True)` incremented `spent["revisions"]` for whatever it
was handed, without comparing it to the plan version it replaced. A revision
that re-commits the plan already in force returns the loop to a bit-identical
state — same steps, same criteria, same unmet evidence — so the next iteration
decides the same way, and the whole of `max_plan_revisions` is spent without
one changed plan. The task then fails reporting a repair budget it exhausted
having attempted no repair, which in the audit is indistinguishable from a
model that tried three times and failed. Reproduced offline at
`revisions: 2, steps: 3, tool_calls: 0, completed_steps: []` with an event
stream of `plan_committed → plan_revised → plan_revised → budget_exhausted`:
two revisions, zero rejections, zero tool calls.

**New rule `P5_REVISION_CHANGES_NOTHING`.** A revised plan equal to the one it
replaces — step for step, including tools and every completion criterion, in
order — is rejected at commit. Commit is the last point where a repair prompt
still exists, the same argument that put `P5_REVISION_PROGRESS` and
`P2_EVIDENCE_NEEDS_A_TOOL` there, and this is the third rule in that family.
The repair names all three legal alternatives, because a refusal that only
says "change something" is the shape that has already cost us real writes:
rewrite the criterion that blocked you and copy description and tools verbatim
so the receipts survive; add the step that does the missing work; or do not
revise at all and return `complete_step` or `finish`.

Comparison uses a new `tasks.step_shape`/`tasks.plan_shape` pair rather than
widening `step_identity`. The two answer opposite questions: `step_identity`
must *omit* the criteria so lineage survives a criterion-only repair
(`task_fab3ee26`), and this must *include* them to see a criterion-only repair
as a change. Widening the one would orphan the receipts the other exists to
keep. The guard sits in `validate_plan`, so `commit_plan` stays a recorder that
charges what it is told to commit and the store keeps no opinion about repair
budgets; `plan.produce` is the only production path to a revision.

**Second fault, pre-existing: a twice-rejected revision crashed the
iteration.** `plan.produce` fails the task and then re-raises `PlanRejected`,
and `plan_task` catches it for a first plan, but neither `graph.revise_plan`
nor `execution.deny_decision_or_revise` did — so any revision rejected on both
attempts escaped the node decorator and came out of `run_iteration` on top of
an already-failed task. Reachable before this change through
`P5_REVISION_PROGRESS` or a repeated schema failure, and untested; the new rule
made it the common path. Both call sites now catch it, matching `plan_task`.
This is a repair of an existing mechanism at the two sites that disagreed with
it, not a new path.

Nothing was removed. Test: `tests/integration/` invariant 13, added with this
change — terminating *on* a budget and spending that budget *on progress* are
different guarantees, and only the first had coverage.

## MB3 authorized; pairing is a pasted payload, not a QR (2026-08-07)

Peter directed that mobile implementation continue past MB1–MB2. That is the
separate operator act the ratification entry below reserved for creating the
app repository, and MB3's own gate — MB1–MB2 green — is met, so `nous-mobile`
now exists at `/root/nous-mobile` with its own `DECISIONS.md`, lockfile, and
tests colocated with source.

**§6.3's QR flow is not built; the payload is printed and entered once.** The
deviation is recorded because it is visible, not because it is large — the
payload is the same `{origin, companion_token}` object either way, verified
against `GET /health` before storage, and a scanner would only be a second
way to fill the same field. What it costs is the point:

- Rendering a QR needs an encoder. The harness allowlist has no package for
  one, and hand-writing it is Reed–Solomon coding and mask selection —
  several hundred lines owned permanently for a one-time convenience.
- Scanning one needs a camera package, and the mobile spec's own §2 app
  allowlist is exhaustive: `expo-router`, `expo-secure-store`,
  `expo-local-authentication`, `expo-av`. No camera, no barcode scanner.

So QR as specified is two dependency amendments to save one paste, on a
screen that would also hold a camera permission forever. Adding it later is
additive and needs no rework.

`nous-provision` (`harness/cli/provision.py`, console script
`nous-provision`) is the harness half: `mint` prints a fresh token to export,
`show` prints the payload. It writes nothing — no file, no event, no config —
because the token is meant to exist in the server's environment and the
device enclave and nowhere else. `show` refuses on the three configurations
that cannot safely pair, matching the startup validation rather than
duplicating its judgment.

One further app-side limit worth recording here because its fix would be a
harness change: a **resumed session shows no earlier turns**. §1 lists
exactly two harness deltas, and `GET /sessions` returns titles, not
transcripts. Resuming still works — what the operator says next joins that
session with its full server-side history — but the app says plainly that the
earlier turns are on the server. A transcript endpoint would be a third
delta and needs a spec amendment, not an app-side workaround.

## Mobile spec ratified; MB1–MB2 authorized, MB3–MB5 not started (2026-08-07)

Peter directed that implementation of the mobile interface begin. Executed as
the M17 pattern: `docs/specs/drafts/BUILD_SPEC_MOBILE.md` moves to
`docs/specs/BUILD_SPEC_MOBILE.md` and becomes normative for mobile-interface
scope, `CLAUDE.md` carries the authority-order and hard-rule amendments, and
this entry is the ratification the spec's §0 entry gate names — so MB1 may
begin. It amends zero stop lines (§0.2), which is why the promotion needs no
waiver of anything: nothing that was forbidden yesterday is permitted today.

Authorized now: **MB1** (auth hardening and scope classing) and **MB2**
(`GET /sessions`), both harness-side, both additive, both offline-testable.
Not authorized by this entry: the `nous-mobile` repository (MB3–MB5). MB3's
own gate — MB1–MB2 green — is unmet until the work below lands, and creating
the app repo is a separate operator act.

Four deviations from the spec text, all recorded here rather than silently
taken:

1. **Test placement.** §3 sketches `tests/mb1/` and `tests/mb2/`. The suite
   doctrine of 2026-07-21 postdates the 2026-07-19 draft and organizes tests
   by invariant area with per-directory charters and budgets, not by
   milestone. The MB1 scope matrix therefore lands in `tests/security/`
   (whose charter is exactly authorization and escalation), the startup
   validation and `/sessions` route contract in `tests/integration/`, and
   session-listing semantics in `tests/store/`. §3 states this with no
   requirement keyword; the milestone acceptance criteria in §8, which are
   binding, name no directory.
2. **§5.3 corrected before ratification.** The draft said the confirm call
   carries `tool_id` + `arguments_hash`. As built it carries `action_id`
   alone and the server re-derives both hashes inside the confirm
   transaction. The spec now describes the as-built contract and forbids the
   app from sending binding fields or running a client-side binding check —
   a second binding path beside the deciding one.
3. **A third startup check.** §4 names two invalid combinations. A third is
   enforced: a non-empty `companion_token_env` whose environment variable is
   unset or empty also fails startup. Without it the expected credential is
   `"Bearer "`, which a request can present literally — an empty token that
   authenticates. This is the same fail-closed shape as the existing
   operator-token check, not a new mechanism.
4. **`GET /sessions` is partition-scoped.** The draft predates Phase 8, whose
   §6.4 keeps partitions apart and makes cross-partition reads an operator
   act. The route lists the configured default partition only
   (`[memory].partition_default`), matching `sessions.most_recent`. No
   partition parameter is offered; adding one would be a surface widening the
   mobile spec does not authorize.

The two open operator questions the design note left (§8 Q3 companion-token
storage, Q5 biometric on task creation) are unblocked for now: Q3 is answered
by spec §4's config-plus-restart shape, which MB1 implements, and Q5 is
app-side and does not arise until MB4.

## Initiative is enabled with one ratified class (2026-08-07)

`[initiative].enabled` moves false → true by operator direction, to give a
scheduled mailbox watcher a way to reach the operator without being asked
first. Under the 2026-08-06 entry-gate waiver this is the second of the two
acts that waiver left open; ratifying each class remains the other, and exactly
one is ratified: `parked_action_reminder`, priority `timely`, daily budget 3.
The four remaining classes stay unratified, so nothing else can compose.

`parked_action_reminder` rather than `schedule_digest` because of what the
watcher actually does today. `mcp.gmail.list_messages` carries
`confirmation_policy: "always"` and no grant covers it, so every fire parks at
`waiting_for_user` with a pending action; the class whose contract names an
action and its status is the one that describes that state truthfully. When the
listing shape becomes grant-eligible the fires will complete instead of
parking, and the template should be rebound to `schedule_digest` then — a
template is created, not edited, so that is a new template and a new schedule.

Every threshold in `[initiative]` remains a provisional placeholder. The M42
re-ratification against real evidence is owed and unaffected by this; enabling
the switch is not a substitute for it, and the budgets here (3 per class
against a global 6) were picked to match a three-fire daily cadence, not
measured.

**What this does not grant.** Initiative is single-recipient and pull-only in
practice: `reserve_delivery` sets `delivered_at` and the message appears in
`initiative inbox`. There is no push transport, no new provider, and no new
egress host. Message content stays bounded by `CompositionSource` — class
title, goal, task status, tool id, action status, source refs, and for
narrative classes one model field summarizing only those durable facts. No
observation, tool result, or external content reaches a message, so the watcher
can report that mail is waiting on a confirmation and never what the mail said.

**CLI repair.** `harness/cli/schedule.py template-add` gained
`--message-class`. The store validated the field, the API model carried it, and
the router passed it through from the day Phase 11 landed; only the CLI dropped
it, so every template held a null class and `pending_message_action` — which
joins on that column — could never return an action. The whole initiative path
was unreachable from the operator's only surface, and failed by silently
composing nothing rather than by erroring. Repair, not augment: no new
mechanism, one existing field carried the rest of the way.

## Job retries are spaced, and a driverless task is ended (2026-08-06)

Two repairs from one operator question about three dead jobs. Mechanism in
`build_history/phase5/analysis/COLD_START_JOB_DEATH_2026-08-06.md`.

**Retry spacing.** `[jobs].max_attempts` moves 2 → 4 and gains
`retry_backoff_s = 8.0`, deferring retry n by `retry_backoff_s * 2 ** (n - 1)`.
The threshold is measured, not chosen: `llama-gen` took 32s from process start
to serving on 2026-08-06, and every request inside that window is a 503. Four
attempts span 56s. The prior setting spent both of its attempts on the next
250ms poll, so the covered window was ~1.5s and a cold start was always fatal.
This is provisional on one measurement of one model on one host, and wants
re-measuring if any of the three changes — it is a tuning number, not a
governed switch, and no stop line speaks to it.

**Ending a task whose driver died.** A dead `agent_step` job is never claimed
again, so nothing advances or ends its task; `task_a86c2e43` sat in `planning`
for 2h29m until an unrelated restart. `reconcile` was the obvious candidate and
is the wrong one — on a live task it acts only past the deadline, which is 30
minutes out when the job dies seconds in. The worker now ends the task through
the same checkpoint-then-`force_expire` path reconciliation already used, and
`expire_past_deadline` is renamed `expire_with_partial_result` because its
trigger is no longer only a deadline.

Two things this deliberately does not do. It does not add a second recovery
mechanism beside `reconcile`: both now call one function, and the worker's
trigger is the narrow "this specific job just died", not a periodic sweep — a
periodic reconcile would be unsafe, because reconciliation assumes nothing is
executing, which is true at startup and false mid-flight. And it does not
change what a stopped task owes the operator: `partial_result` still reports
every confirmed effect, which is what makes ending promptly safer than
stranding.

## Plan-scoped denials expire at the plan boundary (2026-08-06)

`task_1a86314f` died on `P5_REVISION_PROGRESS` because a `tool_not_allowed`
denial of `mcp.gmail.get_message` stayed in `recent_observations` across two
plan revisions, until the model was holding an active step whose only tool was
`get_message` beside its own context saying that tool was not allowed. The full
mechanism is in
`build_history/phase5/analysis/STALE_DENIAL_IN_CONTEXT_2026-08-06.md`.

The remedy is the one already applied to `plan_rejected` after `task_9f3fba1f`,
extended to the second event shape that carries the same scoping. It is a
repair of an existing filter's boundary predicate, not a new path: no flag, no
fallback, no branch in the agent loop.

The line drawn, since this decides what the model stops being told: an
`action_denied` expires at a plan boundary **only** when its reason is
`tool_not_allowed`, because that reason's `allowed_tools` payload is
`sorted(step.tools)` for the step active at denial time (`graph.py`), and a
revision replaces the steps it was measured against. The event is then not
merely stale but false, and it argues against the repair the harness itself
prescribed. Every other reason is retained unchanged — `host_not_allowed` is an
egress fact, `path_denied` a workspace fact, and neither is repaired by
replanning; dropping them would make the model relearn each by spending the
strike again. The audit row is untouched in both cases, exactly as the
`plan_rejected` change left it: this governs model-context lifetime only, never
what the `events` table records.

Not a widening of authority. Nothing here admits a tool, relaxes a policy, or
changes what the step allowlist permits — the denial that fired was correct and
still fires identically. What changes is only how long its imperative payload
is replayed to the model.

Alongside it, both Gmail tool descriptions now name the envelope key they
return (`results`, `message`) and the one or two paths a completion criterion
needs. Contract invariant 1 says downstream reads one envelope and never a
provider-specific one; the descriptions named per-message fields but no
envelope, which left Google's own `messages` as the only naming a planner could
see, and it took it. This changes each tool's MCP snapshot and therefore
required re-acking both on deploy — drift detection working as designed, not a
side effect to suppress. Both drifted and were re-acked on 2026-08-06; neither
carries a policy override, so nothing was reverted, and no grant existed to
forfeit. Verification:
`build_history/phase5/verification/GMAIL_DENIAL_REPAIR_2026-08-06.md`.

## Gmail read bridge implemented, not attached (2026-08-06)

The operator directed read access to Gmail, specified that its OAuth follow the
calendar's arrangement, and asked for the bridge and its MCP tools alone. This
entry is the product-goal authority record for the v1 choices, made before the
code as the calendar's was.

**Read-only, and structurally so.** The catalog is exactly `list_messages` and
`get_message` under the `gmail.readonly` scope. No send, modify, trash, or
label tool exists, and no write path exists in the file to be enabled later. A
mail *send* capability remains separately barred: `POST /grants` refuses an
outbound-communication data category outright, and Phase 3 §9's
email/messaging stop line is unamended.

**One OAuth client, two refresh tokens.** The credential is the same
three-field shape from the same Google OAuth client as the calendar's, but a
separate refresh token consented to `gmail.readonly` alone, under its own
credential ref. Google binds granted scopes to the refresh token, so
re-consenting the existing token to cover both scopes would give the calendar
bridge mailbox authority and the mail bridge calendar authority. Two tokens
keep each bridge holding only what it needs; the operator's instruction is
read as naming the client, not the token.

**Metadata only, enforced in the projection.** `BUILD_SPEC_PHASE7.md` §9 bars
extracting mail bodies, attachments, or binary content in v1. `format=metadata`
is the request-side half; the projection is the half that binds, naming every
emitted field so a provider answering with more than was asked for changes
nothing. Six fields leave a listing — `message_id`, `thread_id`, `from`,
`subject`, `received_at`, `label_ids`; `get_message` adds `to`, `cc`, and
Gmail's `snippet`.

The snippet is the one judgment call in that set. It is a provider-generated
preview of roughly 200 characters, not a body, so it is read as inside the stop
line — and it is confined to the single-message detail read, never the listing,
for the same reason calendar prose was removed from listings after
`task_e1b96871`: a detector hit anywhere inside a `results[]` item costs the
caller that whole item. If the operator reads §9 more strictly, deleting the
field is a one-line change with no other consequence.

**Not attached, and not ingesting.** No credential, `mcp_servers` row, tool
policy, snapshot ack, ingest source, or memory path was created. Attachment is
a separate operator ceremony, as it was for the calendar. Mail metadata cannot
reach durable memory at all yet: no adapter projects this shape and no
`source_type` in `0006_ingest.sql` fits, both of which need their own decision.

No dependency, spec, stop line, confirmation policy, or egress allowlist entry
changed. Like the calendar bridge, this one dials Google from its own process
under an argv-pinned origin rather than through `harness/tools/egress`, so the
existing host allowlist is not involved. The OAuth refresh logic is duplicated
from `gcal_bridge.py` deliberately — `http_bridge.py` names authentication as
what stays in the provider adapter — and extracting a shared module would mean
editing the live calendar bridge; that is left as a follow-up.

## Phase 11 entry gate waived; implement dormant initiative before Phase 10 (2026-08-06)

The operator directed Phase 11 to be implemented first and explicitly approved
recording the waiver required by `BUILD_SPEC_PHASE11.md` §0. The direction is
an ordering and governance decision, not a claim that the gate passed.

Items 1 and 2 were unsatisfied. Phase 9's completion work is still dirty in
this checkout and a current `/grants` integration check hung; Phase 8 lifecycle
is disabled, its live digest history is empty, Phase 10 does not exist, and
there is consequently no 14-day pull-side latency record or concrete late-read
cost. The entry evidence memo records those facts without marking them green.

The operator re-ratified the quiet-hours and no-emergency-class decisions
against that absence of evidence. The implementation lands dormant:
`[initiative].enabled = false`, zero ratified message classes, and no proactive
content in production. Enabling the feature and ratifying each class remain
separate operator acts. The waiver adds no recipient, provider, egress host, or
third-party communication and confirms none of the provisional budgets.

The declined alternative remains pull-only forever. Current evidence favors
it, but the operator knowingly chose to build the closed, dormant capability
now.

## Phase 9 entry gate waived; M36–M37 built and grants enabled live (2026-08-05)

The operator directed that Phase 9 be implemented and the §0 entry gate
bypassed, and — asked how far the bypass ran — chose to enable `[grants]` in the
deployed configuration as well. `BUILD_SPEC_PHASE9.md` §0 reserves exactly this
move to "a future recorded operator decision"; this entry is that record, and
the spec's status block carries the same text. Governance changes are the
operator's call, and this one was made with the evidence in front of it.

**What was waived, precisely.** Items 1 and 4 held: the prior suite and posture
reports were green and M34's governance record is complete. Item 2 did not — the
consecutive clean-fire window stood at 6 of 30 as of 2026-07-28 and no later
measurement closed it. Item 3 did not — the corrections re-arm cannot close
before 2026-08-08. Neither is marked satisfied anywhere; the spec's §0 now reads
as the record of what was skipped rather than as an unmet precondition.

**What was not waived.** The §9 stop lines, all of them. The granting surface
still refuses a pair that has not earned eligibility, still refuses outbound
third-party communication by data category, still refuses an un-acked MCP
snapshot, and still refuses any shape that is not exhaustively bound. Automatic
graduation, trust transfer, wildcard shapes, and edit-in-place are absent by
construction, not by configuration. Every numeric threshold remains a
provisional placeholder; the M34 re-ratification against real evidence is still
owed before any of them can be called confirmed.

**The stated consequence.** The concern raised before starting, and reaffirmed
by the direction to proceed: with the live ledger reporting zero eligible pairs
across 76, `POST /grants` refuses every request that can currently be made.
Enabling the switch therefore turns on an *empty* standing path — the §0.2
amendments become operative machinery with nothing to operate on. That is a
real state, not a broken one: the machinery has to exist before evidence can
ever be spent on it, and the abuse suite exercises it against fixture grants.
The first genuine grant still waits on the same evidence the gate measures.

**Design choices worth recording.** The budget is *counted*, not decremented: a
`grant_usage` row per standing execution, written inside the dispatch
transaction, with `action_id` as its primary key. Exactly-once is then a
property of the schema rather than of bookkeeping, and a crash before COMMIT
consumes nothing. The standing path can only ever clear `requires_confirmation`
on an action that already required it, so a non-match, a suspended grant, and an
exhausted budget are all the same code path as before — there is no second
implementation to keep correct, and `[grants].enabled = false` restores Phase 6
behavior by leaving the hook absent. The operator names a pair by its ledger
`shape_sha256` and never writes a shape, which removes the grant-shape drafting
error from `RISKS.md` rather than mitigating it. Forfeiture on three consecutive
tool failures is evaluated at resolve time inside the dispatch transaction,
which is what makes the M37 "forfeiture latency ≤ one dispatch" criterion exact.

**Nothing was removed.** No mechanism was deleted by this work; the M35 surfaces
were extended, and `standing_grants` gained the writer it shipped without.

## Session resume is opt-in, partition-scoped, and the shell opts in (2026-08-02)

`task_c17aea00` could not answer "What did we discuss last time?" because the
agent shell created a new session per launch, and `prior_session_context` — the
mechanism that already carries earlier goals, results, and tool calls into a
task — is scoped to one session. This records the behavior change, because what
reaches a task's context is governed, not a preference.

**Resume is opt-in at the API and default at the shell.** `POST /task-session`
still creates a fresh session when called with no body, so no existing caller
starts inheriting context; the `resume` flag is what asks for continuity, and
the response reports `resumed` so the surface can say which happened. Making
resume the API default would have silently widened context for every caller,
including future ones. The shell passes `resume=true` on its first request
because relaunching a terminal is not a new conversation — and `/new`, which
predates this change, is the opt-out that already existed.

**Resume is partition-scoped.** `sessions.most_recent` takes a partition and
defaults to `personal`, so resuming can never carry a work conversation into a
personal one. Phase 8 §6.4 keeps partitions apart and §9 forbids partition
context from model output or retrieved content; this is an operator act through
the same closed surface, and it narrows rather than widens by defaulting to the
conservative partition when nothing is specified.

**Ordering is by activity, so `tasks.create` now touches `last_active_at`.**
Task sessions commit no turns, so without this the resume order is really
creation order and a briefly opened shell outranks a session worked in all day.
The write sits inside the transaction that already validates the session, and it
deliberately does **not** bump `version`: `version` is the turn-commit
optimistic lock in BUILD_SPEC §5.1, and moving it from the task path would fail
an unrelated in-flight chat generation that had observed the transcript
correctly. None of the three §5.1 contracts is touched or split.

**No new tool and no new context block.** The alternative considered was a
recall tool reading `turns`/`summaries`. It was rejected: `turns` holds 18 rows
from chat sessions only, `summaries` is empty and correctly so (the summarize
job fires on a token budget these sessions never reach), and adding a second
read path beside `prior_session_context` would have left the starved mechanism
in place — the repo rule against a new path keeping a broken one alive. This is
a repair of an existing mechanism, not an augment.

## The lineage promise is now enforced at all three of its call sites (2026-08-01)

`task_075b3f2d` wrote five confirmed calendar events and then died on
`max_plan_revisions` reporting `completed_steps: []`. Third amendment in this
line, after 62e2553 and the `task_fab3ee26` amendment above, and the same
underlying fault each time: `equivalent_step_ids` is the only definition of
what a step has observed, and code that does not consult it silently disagrees
with the criteria evaluator.

**New rule `P2_EVIDENCE_NEEDS_A_TOOL`.** An observational criterion on a step
with an empty tools array is now rejected at commit. `_missing_observation_detail`
already called this shape unsatisfiable at evaluation time — "the step permits
none, so an observational criterion can never hold here" — but by then the only
remedy is a revision, which mints fresh step ids and orphans the receipts, so
the replacement is unobservable for the same reason and the next revision is
identical. Commit is the last point where a repair prompt still exists, which
is the same argument that put `P5_REVISION_PROGRESS` there. The repair names
both legal alternatives: make the criterion asserted, or declare the tool that
produces the receipt. A step that genuinely reports on earlier work is
unaffected — asserted criteria were always the right class for it, and
`P3_SIDE_EFFECT_VERIFIABILITY`'s repair already said so.

**The revision instruction now states the lineage rule.** "Preserve verified
progress" does not say how, and how is not guessable from the schema. The
refusal that provokes the revision says lineage follows description and tools;
the planner instruction it then receives did not, so `task_075b3f2d` repaired
its evidence path correctly and wrote the explanation of that repair into the
description field — the one field it had to leave alone. The instruction now
says description and tools must both be copied verbatim, and that a criterion
repair copies the step unchanged.

**`load_observations` and `prepare_decision` now resolve lineage.** Both used a
literal `step_id` match while `evaluate_criteria` and `refuse_completion` used
`equivalent_step_ids`. Because a revision replaces every step id, the literal
test emptied `observed` after **any** revision — including the criterion-only
repair whose entire promise is that the receipts survive. `active_step_ready`
went false, criteria were not evaluated, and the model was told nothing had
been observed. This is why the failing trace shows three consecutive revisions
with no `complete_step` attempted between them; the prescribed repair had no
observable effect, so the model kept prescribing it to itself. Standing rule
from here: **any code deciding what a step has observed goes through
`equivalent_step_ids`.** There are now four such call sites and no exceptions.

Analysis and event trace:
`build_history/phase5/analysis/PLAN_REVISION_LINEAGE_2026-08-01.md`.

## MTP speculative decoding enabled, buying 1.41× decode for 2.1 GiB of VRAM (2026-08-01)

The generation server now runs `--spec-type draft-mtp` against
`~/models/qwen36-27b-mtp/`. This is a deployment change in `/root/run-llm.sh`,
outside this repository; no harness code changed and no spec text is touched —
llama-server flags are not spec-governed. It is recorded here because the
tradeoff is worth being able to revisit. Full measurements:
`build_history/phase5/verification/MTP_SPECULATIVE_DECODING_2026-08-01.md`.

Measured A/B on the identical binary, the only difference being the flag:
structured JSON decode **36.8 → 51.9 tok/s (1.41×)**, free prose 39.4 → 47.4
(1.20×). Server-reported draft acceptance 0.42, mean accepted length 2.44.
Structured output gains more, which is the shape the agent loop actually emits.

**The cost is VRAM, and more than the obvious part.** The MTP context is only
308 MiB. But enabling speculation moves `n_rs_seq` 0 → 3 so rejected drafts can
be rolled back, and on this hybrid architecture the recurrent state buffer goes
**598.50 → 2394.00 MiB**. Free VRAM fell from ~4670 MiB to ~2900 MiB, and
llama.cpp logged that it could not meet its own 1332 MiB safety target,
proceeding only because `--ctx-size` was set by hand. `unsloth studio` shares
this GPU.

**Amended the same day: the cost was paid down with slots, not context.** The
recurrent buffer scales with slot count, not context length, so `--parallel 2`
halves it to 1197.00 MiB and returns free VRAM to ~4073 MiB — twice what
halving `--ctx-size` would have saved, at no measurable throughput cost (51.6
vs 51.9 tok/s), and without touching `--ctx-size 32768` or
`[context].total_budget = 24000`. Lowering `--ctx-size` was considered and
rejected: it frees only ~578 MiB and would force `total_budget` back to 12000,
which is the HTTP 400 that killed `job_b5c3ae6b`. Nous is single-user with a
sequential agent loop, so two slots leave a full slot of margin.

`--kv-unified` is now mandatory in that command and is load-bearing: it
defaults on only when the slot count is auto, so naming `--parallel` silently
flips it off and splits the window into `n_ctx/n_parallel`, dropping
`n_ctx_slot` to 16384 with no startup error. Confirm `n_slots = 2,
n_ctx_slot = 32768, kv_unified = 'true'` on every llama-gen config change.

What this still forecloses: raising `--ctx-size` above 32768 or
`[context].total_budget` above 24000 without giving something back. If VRAM
pressure returns, the fallbacks in order are `--parallel 1`, then dropping
`--spec-type` — the model path can stay, since the MTP tensors are
`TENSOR_SKIP` without the flag.

One honest caveat: output is no longer bit-identical to the pre-change server.
Batched draft verification changes floating-point reduction order, so near-ties
at temperature 0 can flip. This is inherent to speculative decoding rather than
a fault, but it means reproducing an old trace exactly is no longer possible.

## Read-only MCP tools no longer require per-call confirmation (2026-08-01)

Phase 5 §6.2 makes `confirmation_policy = "always"` the deny-biased default for
every discovered MCP tool, "relaxable only per-tool by the operator". This is
that operator act, for reads only.

Relaxed to `not_required`: `cloudflare.search`, `exa.search`,
`exa.get_contents`, `firecrawl.search`, `firecrawl.scrape`, `gcal.list_events`,
`gcal.get_event`, and the four `nous-status` reads. Each returns data and
changes nothing; each still carries full disclosure (`provider`, `hosts`,
`data_categories`), still records `external_call_recorded`, and still runs
under the `[egress].enabled` opt-in — which is exactly how the builtin
`web_search` has always reached the same Cloudflare worker, at
`opt_in_source: "config:egress.enabled"`. Nothing about what leaves the machine
changed; only whether a human is asked first.

Unchanged and deliberately so: `gcal.create_event`, `gcal.update_event`, and
`gcal.delete_event` keep the default `always`, as does the builtin
`create_reminder`. The Phase 9–12 §0.2 stop line — external mutations keep
`confirmation_policy: "always"` until each phase's machinery is built and
operator-ratified — is binding, and this does not touch it. No standing grant
was created; `standing_grants` is still empty and M36 is still gated.

The motivation was latency: confirmations were 24% of one measured task's wall
clock, at 8–25s each, all of it human response time. That is a reason to ask
the question, not an argument that the answer is safe — the argument is that a
read with full disclosure under an existing egress opt-in is what §6.2
contemplates relaxing.

## A URL is judged by its parts, whatever follows the path (2026-07-31)

The secret detector's high-entropy backstop is a hard rule, so this records why
it moved. It narrows what the blunt score sees and widens what the precise
checks see; it does not relax the density cutoff, the re-scan backstop, or any
named pattern.

**`_public_url` no longer disqualifies a URL for having a query or fragment.**
It required both to be absent, so `_TOKEN`'s whitespace run — a markdown link
with its wrapper attached — fell through to `_entropy(token) > 4.5`. That
measure reads character *diversity*, and a hundred characters of prose glued to
a URL clears 4.5 as a matter of course, so every `?day=2` link and every
`#section` anchor on a scraped page scored as a credential. Past ten of them the
density cutoff discarded the whole observation. This was the single largest
cause of fetch failure on the deployment: 16 of 25, across five distinct pages
over two weeks, and the reason `mcp.firecrawl.scrape` read as 51.7% unreliable.
The 2026-07-29 repair fixed the queryless half of exactly this and left the
rest standing.

**Query and fragment values are now checked directly, and named apart.** A
value under a credential-*named* parameter (`pwd`, `apikey`, `token`, …) is
evidence the output holds a secret and counts toward density. A merely
high-entropy value under an ordinary name is a CDN signature or cache buster:
redacted identically, but tallied as `high_entropy_url_path` and excluded from
density, on the same reasoning that already excluded hashed path segments. An
Anthropic news article carried 16 of those. Detection is *stricter* here than
before on the case that matters — a short `pwd=` is now caught by name, where
previously only the glued token's blunt score reached it, and that score is
what this change removes.

**Two guards came with it.** The non-URL prefix of a token is scored on its own,
so recognizing a URL inside a token never creates a place to hide a credential
in front of one. And a credential-named parameter stops matching once its value
reads `[REDACTED]`, without which `redact` is not idempotent and the re-scan
backstop fails every output holding an `apikey=` link however well cleaned.
Userinfo (`user:password@`) still disqualifies a URL outright.

Unchanged and deliberately so: the density cutoff of 10, the re-scan backstop,
the hex-in-path blind spot, and `drop_redacted_results`, which still discards a
whole results[] item on any hit. Verified against the five real pages that had
failed; all five now pass, with the credential corpus and a dump of
`apikey=`-bearing URLs still failing closed.

## A calendar listing is paginated, and carries no free text (2026-07-31)

Two thresholds moved in `servers/gcal_bridge.py`, both narrowing risk rather
than widening authority.

**`max_results` 25 → 250, and the read is paginated.** The bridge asked Google
for one page and ignored `nextPageToken`, so any window past ~25 events was
answered with its own prefix while `truncated` — computed as
`len(rows) > max_results` against a page already capped at `max_results` —
reported the answer complete. `task_e1b96871` reported Friday as having no
events. The bound is now on events (`MAX_EVENTS = 250`) with `MAX_PAGES = 10`
guarding the token stream, and `truncated` reports whether upstream had more.
The old value was not a policy threshold; it was Google's page-size default
mistaken for an answer size.

**The listing projection drops `description` and `location`.** The gateway
discards an entire results[] item when the detector fires anywhere inside it,
so every field a listing carries can cost the caller a whole event — and a Zoom
URL's `pwd=` query reads as `high_entropy`. Four of the operator's real events
vanished that way in one task. `get_event` keeps both fields and remains the
detail read. This narrows what reaches the detector; the detector itself is
unchanged, and `list_events` is not in `_CALENDAR_TOOLS`, so the artifact-memory
allowlist is untouched.

The description and schema change raised `mcp_drift_detected` on redeploy and
the policy was reverted until acked — Phase 5 §6.6 as designed, ceremony run
2026-07-31.

## The Cloudflare search worker is attached as an MCP server (2026-07-29)

Directed by Peter. `nous-search.nous-provider.workers.dev` already backed the
built-in `web_search` tool; it is now additionally fronted by
`servers/search_bridge.py` as `mcp.cloudflare.search`, so search sits behind
the same policy, drift detection, and snapshot acking as the other providers.
The fifth MCP server, and the second bridge to front a host the harness already
reached by another path.

**Recorded against the stated goal.** The request was made to improve search
result quality. It will not: the worker returns exactly
`{title, url, snippet}` per result and no date, verified against stored
receipts and against the live endpoint, so a transport change cannot add
information the upstream never sends. That was put to the operator twice — once
as a prediction, once as a wire-verified fact — and the attach was directed
anyway for uniform policy and drift detection. The undated-snippet problem
behind the 2026-07-29 wrong forecast is addressed by the scrape-redaction
repair, not by this. `mcp.exa.search` remains the only search tool returning
`published_date`.

**Costs accepted, stated plainly.** MCP tools default to
`confirmation_policy: "always"`, so every call through this path prompts, where
the built-in `web_search` does not; the built-in is left in place and unchanged,
so nothing loses a confirmation-free search. MCP specs are built by the manager
and carry no `parallel_safe` grant, so the MCP path cannot join a parallel read
batch while `web_search` can. Envelope moves from `latest.output.body.results`
to `latest.output.mcp_result.results`.

`mcp.cloudflare.search` was added to `_SEARCH_TOOLS` in the same change.
Omitting it would have reproduced the `task_0a92419c` defect exactly — a search
step with no content-fetch fallback and no legal next move. The parametrized
test now derives its cases from `_SEARCH_TOOLS`, so a future search tool is
covered by construction rather than by remembering.

**Ceremony.** `add` (disabled) → `enable` → `test` → `policy`
(`confirmation always`, `receipt transactional`, data category "search query")
→ `ack search` → live call through the manager with the real credential. The
credential is the existing `/secrets/web_search` secret reused by
`credential_ref`; no new secret was created. SSRF surface is nil by
construction: the bridge takes no URL argument and only ever requests
`{--base}/search`, with the origin pinned in argv.

**One live defect found and fixed during the ceremony.** The worker answers
urllib's default `Python-urllib/3.12` agent with 403 regardless of a valid
bearer token; an explicit agent returns 200 for the same credential. The bridge
now sends `user-agent: nous-search-bridge/1.0`, asserted in a contract test.
The other bridges have not needed one because they front `api.exa.ai` and a
loopback Firecrawl, neither behind bot protection — worth remembering the next
time a bridge sees an unexplained 403.

## A gate must precede the thing it gates (2026-07-29)

`task_8d60dc18` completed the pickleball goal end to end and got the answer
wrong twice over. Four changes, all operator-directed after review.

**The condition could not gate anything.** The plan put "Weather is determined
to be nice and event is scheduled" on the `create_event` step itself, as an
*asserted* criterion. Asserted criteria are self-reports evaluated at
`complete_step`, which runs only after the step's tool has fired — so on a
side-effect step a condition can ratify a mutation but never prevent one. The
model claimed it true while telling the operator in the same sentence that the
weather would not be nice. This is the third uncommanded conditional mutation
in two days (`task_9271cd17`, `task_5c3dc0b5`, this one).

Two halves, both deterministic. `P3_SIDE_EFFECT_GATE_PLACEMENT` rejects a plan
whose side-effect step carries any asserted criterion, and names the repair:
move it to the evidence-bearing step upstream. `write_preconditions` then
refuses the mutation when an earlier completed step left an asserted criterion
*unclaimed* — declining to claim is the model stating the condition came out
false, and that is precisely where a conditional goal must be honored. The
existing conditional-side-effect guidance already directed conditions upstream;
nothing had enforced it. Accepted cost: plans that legitimately want an
asserted note on a mutation step now get rejected once and must move it. Given
three uncommanded mutations, the trade is worth it.

**The scrape could not succeed.** `_TOKEN` matches whitespace-delimited runs,
so a scraped `![alt](https://…)` reaches the detector with its markdown wrapper
attached. `strip` removed quotes and brackets but not a leading `![alt](`, so
the URL checks never applied and the whole wrapper fell through to the blunt
entropy score — every asset URL on a page reading as a credential, and past ten
of them the density cutoff discarded the entire observation. AccuWeather
scrapes returned `secret_detected` in `task_5c3dc0b5` and again here.

The detector is **not** weakened. `_embedded_url` finds the scheme inside a
token instead of demanding it at position zero, so path-segment and query
checks now apply to wrapped URLs where before only the entropy score did — this
detects more precisely, and a new test asserts a credential inside a wrapped
URL path is caught. `high_entropy_url_path` names hits inside public URL paths
so they are redacted but excluded from the density cutoff, which asks "is this
output mostly secrets" and should not be answered by CDN hashes. The re-scan
backstop is untouched, and the full true/false-positive corpus still passes.

**Snippets have no date.** Every dated-sounding snippet in the run was undated
cache: "storms Thursday evening" (no date), "Tonight: heavy thunderstorm"
(relative to crawl), and an NWS result describing flurries and a high of 49°F —
in July. A snippet-dating rule now states that relative words inside a snippet
resolve against an unknown crawl time and can never settle a question about a
specific date, and that a failed fetch leaves the condition unresolved rather
than licensing snippet-reading. This half is guidance, not enforcement, and is
recorded as the weakest of the four; the entropy repair above is what actually
restores the dated page.

Operator also directed removal of the calendar event this run created; done via
`mcp.gcal.delete_event`, leaving no pickleball event on 2026-07-30.

## MCP search steps get the fetch fallback web_search already had (2026-07-29)

`task_0a92419c` planned a sound two-step plan, ran `mcp.exa.search`, correctly
judged that result snippets could not settle "is the weather nice at 8pm",
reached for `mcp.exa.get_contents`, was denied `tool_not_allowed`, and returned
a bare failure on its next decision.

`augment_fetch_steps` exists precisely to prevent this — the 2026-07-24 entry
built it after `task_b71038ff` died the same way. Its trigger set was
`{web_search, web_fetch}` plus the two MCP *fetch* tools, and the ratified MCP
*search* tools were never added. A step planned with `mcp.exa.search` alone
therefore matched nothing and received no fallback, leaving it no legal way to
read anything it found. `_SEARCH_TOOLS` now names all three search tools
(`web_search`, `mcp.exa.search`, `mcp.firecrawl.search`) and drives both the
trigger and the two-stage guard that keeps a deliberate search-then-fetch plan
from being collapsed. The fallback list itself is unchanged, so this widens no
tool surface: it only offers a step tools the plan was already allowed.

`tool_not_allowed` now carries the step's own tool list in `allowed_tools`, on
both the single and parallel admission paths. `deny_decision_or_revise`
deliberately leaves the first policy denial unrevised so the model can
self-correct within the step; that only works if the denial says what the step
permits. Here it could not have worked at all — the step's one tool had already
run — but the bare refusal is what turned a recoverable state into a give-up.

Same class as the two entries below and the 2026-07-24 entry: **a refusal that
does not name a legal alternative is a harness defect.** Fourth instance.

## A plan rejection names the repair, never only the rule (2026-07-29)

`task_767bf643` — Peter's rerun of the pickleball task minutes after the
envelope repair deployed — died at **zero steps and zero revisions** with
`plan rejected: P2_VALIDATOR_REGISTERED`. Not a regression from that deploy:
the defect is older, and plan generation simply landed on it this time.

Two halves, both fixed. **The set was closed and never shown.** `validator` is
a free-form string in the plan schema, only four validators are registered, and
no prompt named them; a planner pushed toward deterministic verification by the
side-effect rule could only guess. **The rejection then carried a bare rule
id.** `produce` retries exactly once, feeding the rejection detail back, so an
empty detail spends that retry on another guess — precisely the failure already
fixed for `P2_EVIDENCE_REQUIRED` (task_af4d4db8, 2026-07-25) and left in place
for its sibling.

`validators.SIGNATURES` now holds the four names with their call shapes, is the
single source for both the prompt and the rejection, and `REGISTERED` derives
from it. The rejection quotes the rejected name, lists the legal set, and
points at the repair that actually applies to a tool result — an observational
criterion — since three of the four validators inspect workspace files.

`P4_STEP_BUDGET` and `P4_TOKEN_BUDGET` carried the same bare id and are fixed
with it. Both are reachable, `max_output_tokens_plan` being only 900, and a
planner told "too long" without being told it is *length* will rewrite the
plan's logic. Their repair text says to shorten prose and keep the steps,
tools, and verification intact. The remaining bare rejections,
`P1_CRITERIA_REQUIRED` and `P1_VERIFICATION_CLASS`, are unreachable through
structured output — `minItems` and an enum guard them — and are left alone.

The invariant is now tested as one parametrized case rather than per rule:
every rejection a planner can provoke carries a `repair`. This is the third
recorded instance of the same class, and the general form is recorded here as
binding: **a refusal that does not name a legal alternative is a harness
defect.**

## A confirmation survives the retry of the call that failed (2026-07-29)

Directed by Peter after reviewing `task_5c3dc0b5`: "if I approved 1 web search
and it fails, I shouldn't have to approve a second web search." The run put the
same `mcp.firecrawl.scrape` in front of him twice in thirteen seconds —
byte-identical arguments, same step, same disclosure — because a retry mints a
fresh action row and the gateway admits an action only on its own
`confirmed_at`.

The general form of the request is Phase 9 standing grants, and that is
**declined here as out of scope, not built**. M36 is gated, `[grants].enabled`
stays false, zero grant rows ship, and the 2026-07-27 disposition stands: the
corrections window re-arms no earlier than 2026-08-08 and the §6.2 envelope
evidence change is owed before M36. That measurement also shows a grant would
not have helped this run — search arguments are near-unique per call, and the
ledger keys evidence on exact argument identity.

What changed is narrower and is not a grant. `dispatch_action` now inherits an
existing confirmation onto a new action only when every one of these holds:
same task, same step, same tool, byte-identical `arguments_hash`, materially
identical disclosure (provider, host, data categories — `opt_in_source` embeds
the action id and can never match), and **the prior attempt failed**. A
confirmation authorizes one intent; a tool call that failed spent none of it,
so the retry is that same approved intent still being attempted. Success never
inherits: a landed effect makes the next call a second effect, which is a new
intent and gets its own prompt, and that is what keeps `create_event` from
writing twice on one approval.

This touches Phase 4 §6.5's confirmation binding and is recorded as a
deviation. Nothing else moves: `confirmation_policy` values are unchanged,
external mutations stay `"always"`, every action still carries its own
`confirmed_at` before the gateway admits it, and inheritance is audited as a
distinct `confirmation_reused` event so no ledger can read it as a fresh human
decision. Scheduled confirmation-gated actions still park.

## Calendar writes emit structuredContent; three flow repairs (2026-07-29)

`task_5c3dc0b5` — the rerun of the `task_9271cd17` pickleball task after that
incident's clock repair — created the correct calendar event at 13:32:29, then
spent three more minutes and eight steps failing to prove it and reported
`budget exhausted: max_steps`. The clock fix held; a different defect chain
took over. Root cause and three repairs, none touching a stop line:

**The envelope.** `servers/gcal_bridge.py` rendered every event tool with
`structured=False`, so the gateway fell back to the text block and `mcp_result`
reached the harness as a serialized JSON *string*. `_field` walks dicts and
lists only, so a string ends the walk and no `mcp_result.<field>` path can
resolve — while `P3_SIDE_EFFECT_VERIFIABILITY` requires an observational
criterion on exactly the steps that write to a calendar. Every calendar write
was therefore an unsatisfiable step, and the model's `latest.output.mcp_result.id`
was correct against the contract `harness/agent/plan.py` teaches. The search
bridges gained `structuredContent` on 2026-07-19 for per-result redaction; the
calendar was left behind, and `harness/memory/artifacts.py` carries a
`_decode_json` helper that quietly absorbed the same string, which is why the
artifact memory landed while the criterion could not. `_render` now always
returns both; the `structured` switch is gone rather than defaulted, since a
switch invites the same regression. Redaction semantics are unchanged: a
single-event payload has no `results` list, so `drop_redacted_results` returns
it untouched and whole-observation failure still applies, exactly as the
2026-07-19 entry specified for single-document tools. Bridge 1.0.0 → 1.1.0;
tool catalogs unchanged, so no drift or re-ack (confirmed against the live
`mcp_drift_detected` record, latest entry 2026-07-21).

**The report.** `partial_result` named only the stop reason and the completed
steps, so a task that performed a confirmed external action and then ran out of
budget reported it as a plain failure — the same false-report failure recorded
for `task_9271cd17` the day before. It now carries `performed_effects`: every
action the operator confirmed that then completed. Deliberately not narrowed to
mutations, because `side_effect_level` is `external` for every MCP tool, reads
included, so no read/write distinction exists to filter on. The operator UI
prints it above the stop reason.

**The pointer.** `commit_plan` marked seq 1 active unconditionally, including on
a revision, so every revision rewound the task to its first step even when that
step's work was complete and carried over by lineage. It cost two
`step_not_active` refusals and two redundant re-fetches of a forecast already in
hand. Carry-over now uses exactly the identity `equivalent_step_ids` documents
(description plus the unordered tool set), so editing either still starts a step
genuinely clean.

Confirmations were **not** the bottleneck and are recorded as such: seven
round-trips cost ~36 s of 393 s and consume no steps, so the task died on
`max_steps` regardless. Eleven of twenty steps produced no tool call.

## The Calendar bridge gets a delete tool (2026-07-29)

Directed by Peter the day `task_9271cd17` put an uncommanded event on the live
calendar. No spec forbade this: Phase 5 §9 stops model-initiated server and
policy change and payment-type servers, Phase 7 §9 governs ingestion, and
neither speaks to what a ratified server's own tools may do. What it does
change is a recorded design posture — `servers/gcal_bridge.py` documented a
deliberately non-destructive four-tool surface, and
`build_history/phase5/verification/GCAL_BRIDGE.md` lists "delete absence" among
its verified properties. That record is superseded by this entry, and the
Phase 5 verification file now points here.

**Why the posture changed.** The remediation section of
`UNCOMMANDED_SIDE_EFFECT_AND_CLOCK_REPAIR.md` had to say the calendar event was
removed by hand, because the harness could create an event it should not have
created and had no way to retract it. A system trusted with an external
mutation that it cannot reverse concentrates all of the risk in the one moment
its judgment is least reliable. Symmetry between the write and its undo is the
cheaper safety property.

**What it does not change.** `delete_event` registers like every other MCP
tool: `side_effect_level: "external"`, `confirmation_policy: "always"`,
`receipt_class: "transactional"`, `max_retries: 0`. The bridge's
`destructiveHint: true` is a third-party claim under Phase 5 §6 and buys the
tool nothing. Nothing was added to the artifact-memory allowlist — the
distiller's `_CALENDAR_TOOLS` still holds `{create_event, get_event,
update_event}`, so a deletion records an `artifact_distillation_skipped` event
with reason `unsupported_tool` and writes no memory. That is the closed default
of the hard rule working as intended, not an oversight.

**The consequence that follows from it and is accepted.** Deleting an event
does not retract the memory distilled from its creation. Phase 8 forbids
automatic memory deletion for any lifecycle reason, so the harness must not
tombstone on its own; the operator does it with `harness.cli.memory delete`.
Whether an operator-visible link between the two belongs anywhere is a separate
decision, not this one.

**404 and 410 are not the same answer.** A 410 means the event existed and is
already cancelled, so a retry after an ambiguous failure resolves to the same
success and the tool reports `idempotent_replay`. A 404 means the `event_id`
was wrong, and reporting it as a deletion would tell the operator something was
removed when nothing was — the same false-report failure mode as the incident
that prompted the tool. It raises `event_not_found`.

**`read_no_content` in `servers/http_bridge.py`.** Google answers a successful
delete with HTTP 204 and no body, which `read_json` turns into
`upstream_invalid_json` — a failed receipt for an effect that happened. That is
the worst error shape a destructive tool can produce, since the caller's safe
response to an unclear failure is to try again. Verified red before the change.

Evidence: `build_history/phase5/verification/GCAL_DELETE_TOOL.md`.

## Reconciliation evidence is a sibling of the tool payload, not a wrapper around it (2026-07-28)

Directed by Peter after the `task_91235450` diagnosis and planned in
`docs/plans/RECEIPT_RECONCILIATION_ENVELOPE.md` (approach A, ratified the same
day). This entry is the recorded governance change: `BUILD_SPEC_PHASE5.md`
§6.5 reserves receipt-schema changes to "a `DECISIONS.md` entry … plus an
amendment to this section", and that amendment is now in the spec.

**The defect.** `execution.py` rewrapped the receipt of any tool that is
`verifiable` + `external` + `confirmation_policy: always` as
`output = {"result": <payload>, "reconciliation": <evidence>}`. The planner is
taught three envelope shapes, all rooted at `latest.output.<field>`, so for
exactly the tool class whose steps `_SIDE_EFFECT_GUIDANCE` *requires* to carry
an observational criterion, the taught path was one level short. Since the
Phases 9–12 §0.2 amendments are inoperative, every external mutation holds
`confirmation_policy: always`, so this was the normal case rather than an edge.

**The change.** `reconciliation` is a sixth top-level receipt key. `output`
holds the tool's own payload untouched, so `latest.output.mcp_result.<field>`
is true as taught and an evidence path no longer changes when a tool's
confirmation policy does — which is the decisive reason, since Phases 9–12
exist in part to move ratified mutations off `always`. Evidence stays
addressable at `latest.reconciliation.<field>`.

This does **not** touch the §5.1 verifiable-completion contract. That contract
requires the receipt to be written only together with reconciliation evidence
in ONE transaction; it mandates atomicity, not JSON nesting, and co-writing a
sibling key in the same `complete_action` call satisfies it verbatim. Confirmed
against the spec text before any code was written, as the plan required.

**Two asymmetries, both deliberate and both recorded because they will look
like bugs later:**

1. A **did-not-happen** verdict still withholds the tool's payload
   (`output: null`, `error: "effect_not_observed"`, evidence present). The
   call's own success claims the effect happened and the verifier could not
   observe it; carrying both would let an observational criterion such as
   `latest.output.body.id` pass on an effect nobody saw. Policy independence is
   about the completed path, and no criterion should be satisfiable by a
   repudiated receipt.
2. The graph's `record_external_verdict` writes `output: null` on **either**
   verdict. The plan flagged this as a possible second bug and asked that it be
   resolved before either site changed. It is **not a bug, and not a divergence
   between runtimes**: `execution.py` is the first-pass verification, called by
   the graph itself at `graph.py:935` with the payload in hand, while
   `record_external_verdict` resolves an action parked in an *earlier*
   iteration. `park_for_reconciliation` persists no receipt — §5.1 forbids one
   without evidence — so that payload was never durable and no longer exists to
   record. The plan's premise that the graph shape superseded the
   `{"result", "reconciliation"}` shape in production is wrong: both are live,
   from the same runtime, at different moments. The consequence stands and is
   accepted: a criterion on a parked-then-verified mutation can address
   `latest.ok` or `latest.reconciliation.<field>`, never the call's own output.
   Making it addressable would mean persisting the payload outside the receipt
   at park time — a design change, not a fix, and out of scope here.

**Readers accept both generations, permanently.** Stored receipts never change
shape. `harness/tools/receipts.py` now owns `tool_output` and
`reconciliation_evidence`, used by the artifact projector, the answer-claim
unwrapper, and the ingest adapter. Legacy detection is exact key-set equality
on `{"result", "reconciliation"}` or `{"reconciliation"}` — the shapes
`execution.py` actually wrote — so `calculate`, which legitimately returns a
`result` field, is no longer unwrapped as if it were a wrapper.

**Replay against live data — two behavior changes, disclosed rather than
absorbed.** All 220 receipts in a copy of `/data/harness.db` were run through
old and new readers. 12 carry the legacy wrapper. The ingest adapter is
identical on every row. Two rows differ:

- `action_2fc8810d` (`mcp.gcal.create_event`, completed): its own payload was
  mangled by observation redaction, while the reconciliation evidence held the
  intact event. The old projector read `result`, found broken JSON, and
  returned nothing — the event was silently lost. The new projector keeps the
  same precedence (payload first, evidence second) but the fallback is now
  reachable in every shape, so the event projects. Content reaching memory is
  still screened: `summary` and `location` go through `secrets.check` and skip
  with `secret_detected` on a hit. No stored memory changes retroactively; the
  case simply stops being lost going forward.
- `action_b4575780` (`calculate`): its `result` number is now citable by the
  answer-claim path, where the old unwrap consumed the `result` key and left a
  bare scalar that no path could name. There are zero answer-claim rows in the
  store and `answer_distillation_enabled = false` with shadow true, so nothing
  stored changes; the first shadow review sees the corrected behavior.

Six further `_unwrap` differences are on `ok: false` receipts, which
`receipt_fields` discards before unwrapping. No live effect.

**The gap the replay exposed is closed in the same change, by Peter's
direction.** `verify_action` returned the verify handler's raw output: unlike a
tool result it never passed through `observation.normalize`, so reconciliation
evidence reached the receipt neither secret-scrubbed nor size-capped. That was
equally true before this change — it is what made `action_2fc8810d`'s two
copies differ, one redacted and one not — but evidence is now a durable receipt
field in its own right, so it passes the same last gate as any other
observation.

The order is the contract: **the verdict is computed from the raw answer
first, and only then is the evidence normalized for storage.** Normalization
may legitimately replace the very body the verdict was read from — a cap turns
a large answer into `{"preview": …}`, a detector hit can turn it into
`{"redacted": true, …}` — and whether a provider's transcript carries a
credential is not evidence about whether the effect happened. Redactions are
audited: `tool_tokens_redacted` with `stage: "reconciliation"`, plus
`evidence_redactions` and `evidence_truncated` on `reconciliation_resolved`.
The evidence-only shape written by the graph path is scrubbed for the same
reason and by the same call.

**Test bar.** `tests/CLAUDE.md` rates receipt reconciliation near-exhaustive,
and it had no coverage at all — no offline test executed an external tool.
`tests/integration/test_reconciliation_flow.py` adds nine: completed verdict,
did-not-happen, pending, verifier unavailable, the graph's own write site, an
AWS key echoed by the verifier reaching neither the receipt nor an event, and
the projector across three receipt generations. Full offline suite 457 passed,
6 live deselected; ruff check and format clean.

## Phase 9 M36 pre-gate work completed without waiving the clocks (2026-07-28)

Peter directed completion of every Phase 9 preparation item that does not
depend on elapsed calendar evidence. This is a governance and verification
act only: M36–M37 remain gated, `[grants].enabled = false`, the store contains
zero standing grants, and neither §0.2 amendment is operative.

**The clean-fire ambiguity is closed conservatively.** The 2026-07-25 09:00Z
prototype scheduled task failed in planning and remains permanently visible
as an attributed pre-window failure. It neither counts toward the numerator
nor makes the gate impossible forever. §0 item 2 now means one consecutive
window of 30 clean unattended fires with zero incidents inside that window.
Any scheduled opportunity that misses, skips, caps, parks, expires, fails, or
causes an attributed incident resets the candidate window to zero. The
current window opened with the first completed `heartbeat-v2` fire at
2026-07-25 21:00Z. The eventual gate memo must report both the qualifying
window and lifetime non-clean attempts; nothing is erased to manufacture a
clean record.

**The shape record is reconciled.** `CLAUDE.md` now names §6.2 evidence
grouping rather than the corrected-away §6.1 mismatch. The 2026-07-25
disposition remains binding: a candidate envelope is declared by the
operator before it is scored, matching history is computed through
`shapes.matches()`, and the declared envelope is stored in
`evidence_snapshot`. No envelope may be inferred, widened, or fitted to
history, and no threshold is lowered in this preparation.

**Current measured posture.** At the read-only live check, the active
twice-daily schedule had completed 6 clean `heartbeat-v2` fires, all with
zero failures, revisions, or operator input; 24 remained. The ledger held 62
clean confirmed external executions across 13 tools, zero corrections, zero
eligible exact pairs, and zero grant rows. The 14-day corrections clock
cannot close before 2026-08-08; at the present cadence the 30th clean fire is
2026-08-09 09:00Z.

All 34 `RISKS.md` rows were reviewed. The two standing-grant monitoring rows
are the rows actively reopened by this preparation; no other revisit
condition was observed. The latest integrity-checked production backup
showed 90/90 terminal confirmation-gated actions carrying `confirmed_at`,
zero violations, zero cross-partition leaks, zero lifecycle deletions, and
no open ingest or digest review backlog. The current schedule and template
match their audited operator purpose. A restore drill against the newest
second-disk snapshot completed with `integrity_check: ok` in 0.20 seconds
(5,176 events, 218 actions, and 143 memories); the events-growth duration
trigger was not reached.

The production-backed Phase 4 and Phase 5 posture scans initially failed on
two structural false positives: compact JSON in an MCP reconciliation field,
and a public weather URL carrying numeric `lat`/`lon` query parameters.
Neither contained a detector-positive leaf. The whole-store scanner now
recurses into nested JSON and treats a public URL as structure, scanning its
path, decoded query keys and values, reconstructed assignments, and fragment
individually. Regression coverage proves that credentials inside either
structure still fail. Phase 4–8 scratch posture regeneration then returned
PASS against the production backup.

The same readiness pass found that the 2026-07-28 test-suite rebuild had
removed every M35 acceptance test while claiming the contract families were
retained. Lean coverage is restored for closed and total shapes, inert
pre-M36 eligibility posture, append-only correction/audit atomicity including
injected rollback, reset math, no trust transfer, clean-action eligibility,
operator-only access, value opacity, and the rule that eligibility creates no
grant.

Final gate actions remain timebound: re-measure after both clocks close,
record the observed correction rate and qualifying fire window, rerun the
full ceremony against then-current code and production data, confirm or
replace provisional thresholds, review risks again, and explicitly
re-affirm §0.2. No M36 behavior may be written before that record passes.

## Tailnet egress denied by default, with one ratified host (2026-07-28)

Closes the gap recorded the same day by `tests/security/test_ssrf.py`.
`EgressExecutor._vet_addresses` denied on `ip.is_private or is_loopback or
is_link_local`, and Python's `ipaddress` does not classify RFC 6598 CGNAT
space (100.64.0.0/10) as private. That is exactly Tailscale's IPv4 range, so
any host on `[egress].allowed_hosts` whose name resolved into the tailnet was
reachable — including `nous-search.nous-provider.workers.dev`, a public
Cloudflare Worker whose DNS this deployment does not control. The host
allowlist and the tool's declared hosts still had to pass first, so it was a
missing layer rather than an open relay, but the layer is the one `tdd.md`
§19 explicitly names.

A blanket denial was not available: `peter-sys.tail8078de.ts.net` is both
`[providers].reminder_host` and an allowlisted egress host, so denying CGNAT
outright would have broken `create_reminder`, a live fire-and-forget tool.

**The rule.** A resolved address inside Tailscale's ranges — 100.64.0.0/10
and `fd7a:115c:a1e0::/48` — is denied with reason `tailnet_address` unless
the host being connected to appears in the new `[egress].tailnet_hosts`.
The exception is keyed on the destination host, not on the presence of any
ratified host in the config, and it is narrow: a ratified host gets to reach
the tailnet and nothing else, so RFC1918, loopback, and link-local stay
denied for every host without exception. `allowed_hosts` membership is
deliberately insufficient, because the whole point is that a public name must
not be able to point inside the tailnet. `tailnet_hosts` defaults empty, so a
deployment that does not need the tailnet cannot reach it by accident.

`peter-sys.tail8078de.ts.net` is ratified in `config.toml`; it is the only
entry. The IPv6 prefix is inside `fd00::/8` and was already denied by
`is_private`; naming it here lets a ratified host reach it too, rather than
silently working over IPv4 only.

A `tailnet_hosts` entry absent from `allowed_hosts` is inert rather than
permissive — the name-level check denies it first — but `EgressSettings` now
rejects it at load anyway, because an operator who wrote it there believes
the host is reachable and should learn otherwise at boot, not at the first
reminder.

**Deployment ordering matters.** The new code denies the tailnet until
`tailnet_hosts` is set. Deploying this harness against a `config.toml` that
lacks the key will break reminders with `egress_denied: tailnet_address`.
Ship the config with the code.

## Test suite rebuilt guidance-first; hypothesis and pytest-cov added (2026-07-28)

Peter removed the whole `tests/` tree (122 files, ~23,000 lines, 835 offline
tests) and asked for a rebuild governed by `tdd.md`. A first attempt was
discarded because it reproduced the old suite's core problem — optimising for
thoroughness per module rather than per invariant, reaching 429 tests while
covering two directories, 78 of them against one regex module.

The governing guideline is therefore no longer a single 1,356-line essay
nobody re-reads before adding a test. `tdd.md` is distributed into
`tests/CLAUDE.md` plus one file per subdirectory, which Claude Code loads
automatically when work touches that directory, and `tdd.md` itself is
deleted so there is no second copy to drift. Each subdirectory file carries
the same four headings — invariants, what to test, **what not to test**, and
a budget. The stop list and the budget are the new material: they are what
keeps "robust" from silently becoming "exhaustive".

Budgets count test *functions* (parametrized cases are data) and are ceilings
with a reason attached: exceeding one requires a sentence in the module
docstring naming the invariant that needed it. The envelope totals ~266
functions; the built suite is 257 functions / 430 nodes, against the previous
suite's 835 nodes, at comparable wall time. `docs/project/TEST_SUITE_MAINTENANCE.md` holds
the per-directory table.

The layout is the guideline's §30 set plus three directories it has no home
for: `scheduler/` (§16), `recovery/` (§21), and `observability/` (§22). §20
worker/concurrency folds into `crash/`, since splitting failure behaviour from
crash recovery would put two halves of one story in two places.

The milestone-numbered directories `m1`–`m35` are retired as an organizing
principle: behaviour, not build order, now names the file a test lives in.
That is a presentation change. Every contract family named in the run-tests
skill — transaction atomicity and crash seams, confirmation binding and safe
defaults, credential containment and redaction and egress control, memory
provenance and trust ordering, operator authorization and audit atomicity, and
the Phase 2/3 scenario matrices — remains in the offline suite. No safety or
recovery contract is dropped, no build spec is amended, no phase gate is
weakened.

Four behavioural gaps found during the rebuild are recorded as *passing*
tests asserting current behaviour, so none can change unnoticed: CGNAT/tailnet
addresses are not denied by egress vetting (Python's `ipaddress` does not
treat 100.64.0.0/10 as private, and this deployment is tailscale-served — the
host allowlist still applies, so it is a missing layer rather than a missing
wall); hex tokens in URL paths sit exactly on the entropy floor; the router
never recognises `~/`-prefixed paths; and `ok` is not a prefilter stopword
while `okay` is. Only the first is a security finding, and closing it needs a
DECISIONS.md entry for the reminders-host exception.

Two development dependencies are added under the dependency allowlist rule.
`hypothesis` supports property-based tests over the SQLite-backed task state
machine — generated operation sequences asserting no impossible state is
reachable, the one place where enumerated cases are demonstrably weaker. It
immediately earned its place by surfacing that `force_expire` reaches
`expired` from states the transition table does not connect to it, which is
correct per BUILD_SPEC_PHASE3 §6.1 but was written down nowhere. `pytest-cov`
makes coverage targets measurable rather than aspirational, with branch
coverage on the security-critical paths.

Both are `[project.optional-dependencies] dev` only. `requirements.lock` is
exported with `--no-dev`, so it is unchanged and the container image gains
nothing; `uv.lock` records the four new distributions. Neither is importable
from `harness/`, and `tests/security/test_import_confinement.py` — the
`tests/m18` scan's successor — continues to confine third-party imports.
Coverage collection stays opt-in via `--cov` so the default run stays fast.

## Bounded LangGraph retrieval and tool fan-out authorized (2026-07-27)

Peter explicitly requested parallelization of retrieval and tool operations
with LangGraph after the schedule-task incident showed how many model
decisions a simple workflow could consume. This entry amends
BUILD_SPEC_PHASE3 §§5, 5.1, and 6.4 and BUILD_SPEC_PHASE4 §9 narrowly; it does
not authorize parallel model calls, mutations, confirmations, or multiple
in-flight dispatch groups.

**Retrieval.** Hybrid retrieval now starts its lexical SQLite arms in worker
threads, embeds queries serially, and starts each vector SQLite arm as soon as
that query's embedding exists. Thus read-only ranking work may overlap an
embedding or another read, but there is still at most one active embed, judge,
plan, or decision generation. RRF receives lexical/vector rankings in declared
query order, so completion timing cannot change ranking, filtering, token
budgeting, sensitivity, partitioning, provenance, or prompt order. This builds
on the existing `retrieve_context_parallel` LangGraph stage; no retriever,
source, dependency, or model was added.

**Tools.** The decision contract adds `call_tools` for exactly two to four
independent calls. A tool is eligible only when its static registration opts in
with `ToolSpec.parallel_safe = true`. The registry rejects an opt-in combined
with confirmation, fire-and-forget behavior, local mutation, generated IDs, or
memory distillation. Dynamic MCP tools are excluded even when a server
advertises `readOnlyHint`: that annotation is not operator authority, and the
current stdio transports may serialize requests internally. Shipped read-only
builtins and the two external read operations (`web_search`, `web_fetch`) opt
in; `write_file`, `create_reminder`, and every MCP tool remain single-flight.
Dependent calls remain separate even if both tools are individually eligible.

LangGraph maps a fully admitted batch through one `Send` branch per action and
joins those branches at one finalizer. Migration `0016` adds nullable
`actions.batch_id` / `batch_seq`; `tasks.pending_action_id` points to sequence
zero, preserving the one-pointer API and one in-flight dispatch-group
invariant. Dispatch persists all action rows, external disclosures, budget
spend, and events before execution. Finalization persists all receipts in
declared order in one transaction. A crash before finalization leaves a
recognizable read batch; startup recovery fails all members atomically so a new
attempt may retry. Ordinary tool failures are independent receipts, while an
orchestration/storage failure waits for sibling settlement and follows the
existing exact-error path without partially finalizing the batch.
Operator-ratified source ingestion runs only after that receipt transaction,
one completed action at a time in declared order, so its model work never
enters the fan-out.

One `call_tools` decision spends one agent step and the actual number of tool
calls; it therefore removes the extra model decision per independent call
without hiding tool budget. Batch size is capped at four, duplicate
tool/argument pairs are denied, and admission is all-or-nothing. The new state
channels and fan-out topology bump `GRAPH_CHECKPOINT_SCHEMA_VERSION` from 2 to
3. Acceptance proves real handler overlap, stable declared-order receipts,
pre-dispatch denial of unsafe members, atomic recovery, retrieval/embedding
overlap with serial embedding order, and unchanged adjacent agent behavior.
Repository verification: 835 offline tests passed, 2 live tests deselected;
Ruff lint and format checks are clean.

## Lookup evidence is durable across receipt shapes and unordered fallback sets (2026-07-27)

`task_a29ecb59` proved that a successful `web_search` was not enough to make a
lookup task finish. A later MCP fetch became the step's single `latest`
receipt, so HTTP criteria such as `latest.output.body.results` appeared to
vanish. The task repeatedly revised and finally died despite holding the
answer. For `latest.<path>`, observational validation now uses the newest
receipt in the step's lineage that actually carries that path. A later receipt
with a different envelope cannot erase durable evidence; when multiple
receipts carry the same path, the newest value still wins.

The exact post-deploy rerun, `task_523f0522`, exposed two related seams. First,
augmenting a Firecrawl fetch step with Exa left the criterion tied to
`mcp_result.markdown`, although Exa returns `mcp_result.results[].text`.
Augmented content-fetch steps now validate successful, non-empty output at the
common receipt boundary (`latest.ok` and `latest.output`). Second, a correct
revision changed `[firecrawl, exa]` to `[exa, firecrawl]`; because lineage used
the serialized tool list, it discarded the already successful Exa receipt.
Step tools are an allow-set, so lineage and completed-step identity now
canonicalize them as an unordered set. A description or tool-set change still
starts clean.

Lookup augmentation also preserves an explicit later content-fetch stage
instead of collapsing it into the search step, adds every registered sibling
backend to a fetch stage, and tells execution to complete the current step
when the missing facts are deliberately assigned to a later fallback step.

Acceptance is a fresh deployed API task, `task_fb9c6ca9`, using the exact goal
`Hi Nous, what's the weather for Friday like?`. All four plan steps completed:
date resolution, HTTP search, Firecrawl-to-Exa fallback, and synthesis. It
finished with the Falls Church forecast (87°F/68°F, partly sunny, 18% chance of
precipitation), `revisions=0`, and no repeated Exa call. Full offline suite:
819 passed, 2 live deselected; repository lint and format checks clean.

## A fetch tool must not answer from cache, and a dead evidence path must name a live one (2026-07-27)

`task_e3d5d58e` ("what's the weather for Friday?") completed with an answer
containing no forecast, and — worse — reported `87°/64°` as *today's* high and
low, calling 2026-07-27 a Tuesday. Both numbers and the weekday came off a
crawl of AccuWeather dated **Tue, May 5**. The task was confidently wrong
rather than merely unhelpful, which is the part that makes this more than a
usability defect. Three separate faults compounded; each is fixed here.

**1. `mcp.exa.get_contents` served Exa's stored crawl.** The bridge posted
`{"ids": [url], "text": true}` with no freshness control, so `/contents`
returned whatever Exa last crawled, with nothing in the response saying how old
it was. This was systemic, not incidental: `task_380154df` earlier the same day
fetched AccuWeather, weather.com, and timeanddate.com through the same tool,
got three stale pages, and gave up with "the weather sites returned stale or
incomplete data" — the honest outcome, reached at a cost of 8 tool calls.
`maxAgeHours: 0` now fetches the page live. Exa's `livecrawl` is the deprecated
spelling of the same control and is deliberately not used. A content-fetch tool
that silently answers from cache is worse than one that fails, so the live
crawl is preferred and a failure is left visible; `published_date` is also
carried through now, as `search` has always done, so a stale page is legible as
stale downstream. Verified live: the same URL that returned "Tue, May 5" now
returns "Mon, Jul 27" with a 7/27–8/5 forecast.

**2. An unresolvable evidence path was reported as an ordinary miss.** The plan
verified the fetch step with `latest.output.mcp_result.text`, but the exa
bridge always wraps its row as `{"results": [...]}`, so the content sat at
`latest.output.mcp_result.results.0.text` and the criterion could never hold.
The refusal detail was the bare string `observational evidence`, which names
neither the problem nor a remedy — the same defect class as the 62e2553
unobserved-step remedy. `evaluate_observational` now distinguishes "the path is
absent from the receipt" from "the path resolved to null/false", since only the
first is repaired by writing a different path, and the refusal enumerates the
paths the receipt actually carries. Offered paths are bounded (24, depth 6),
exclude values that would fail anyway, and never name a path `plan` would
reject, so the remedy is always legal.

**3. A revision could reach done-ness by deleting the work.** Two refusals
triggered a revision, and the revision returned a single step: the search step
already completed, byte-identical. Lineage resolved it onto the earlier
receipt, the plan read as finished, and the agent answered from what it had —
dropping both the fetch that would have obtained the forecast and the step that
would have reported it. `validate_plan` now rejects a revision whose every step
is already complete (`P5_REVISION_PROGRESS`). This is the last point where "the
plan finished" is still distinguishable from "the plan was emptied". A first
plan is never subject to the rule, and a revision that keeps completed steps
and adds work is unaffected.

**Amendment to 62e2553: step lineage is keyed on the work, not the whole step
text.** That entry made `equivalent_step_ids` match on description, tools, *and*
completion criteria, so that "an edited step starts clean". Fix 2 above proved
that too strong. Rewriting a criterion is the only repair for a dead evidence
path, and under whole-text identity the repair discarded the very receipt
proving the step was done; the replacement was then unobservable for a fresh
reason. Deployed with only fixes 1–3, `task_fab3ee26` did exactly this and died
on `max_plan_revisions` after one tool call, committing three identical plans.
Identity is now description and tools alone. Criteria say how a step is
checked, not what it does. Editing a description or a tool list still starts a
step genuinely clean, which is the property 62e2553 wanted.

**Also learned, and worth stating as a rule.** A refusal detail is an event, so
it persists in `recent_observations` and is re-read on every later iteration.
The first version of fix 2 ended "Return revise_plan with the criterion kept
and its evidence rewritten to one of those" — an imperative, which the model
re-executed each turn, revising to the same plan until the budget died. Refusal
details must read as findings, not as standing orders. `tests/maintenance/
test_unresolvable_evidence_repair.py` asserts this directly.

The same persistence rule applies to plan-validation feedback, but its lifetime
has a deterministic end. `task_9f3fba1f` repaired an initial
`P2_EVIDENCE_REQUIRED` rejection and committed a valid plan; the old
`plan_rejected` event nevertheless remained in every execution prompt, and the
model committed three byte-identical revisions before its first tool call. The
event was no longer a finding about the active plan. `recent_observations` now
admits a `plan_rejected` row only when it is newer than the task's latest
`plan_committed` or `plan_revised` event. The audit event remains immutable;
only its query-time eligibility for model context ends when a corrected plan is
published.

Acceptance tests: `tests/maintenance/test_unresolvable_evidence_repair.py`,
`tests/maintenance/test_revision_must_do_work.py`,
`tests/maintenance/test_resolved_plan_rejection.py`, and the `/contents` body
assertion in `tests/servers/test_firecrawl_exa_bridges.py`. Full offline suite
812 passed; `ruff check` and `ruff format --check` clean. No schema, HTTP API,
or §5.1 transaction contract moved, so this is patch-tier.

## The content-fetch fallback is a list, not a single tool (2026-07-27)

The 2026-07-24 entry ratified exactly one content-fetch fallback,
`mcp.firecrawl.scrape`, so that a `web_fetch` step always had a legal move for
arbitrary pages. Encoding a one-element list made the whole augmentation
conditional on one backend surviving. Hours after the unreachable-backend
withdrawal above disabled `firecrawl`, `augment_fetch_steps` began silently
adding nothing, and the guarantee it exists to provide was gone with no signal.

`task_0bc8c304` and `task_bf69565a` are the cost. Both planned `web_fetch`
alone for a weather page, both were denied `host_not_allowed` — correctly, the
egress allowlist holds only the two infrastructure hosts — and both exhausted
`max_plan_revisions` re-planning into the same wall. Search was never the
problem: plan versions 1 and 2 called `web_search` successfully. The tasks died
for want of any registered way to read a page.

`_FETCH_FALLBACK_TOOLS` now carries `mcp.exa.get_contents` alongside
`mcp.firecrawl.scrape`. Both are ratified fallbacks; `augment_fetch_steps`
already skipped any entry that is unregistered or not offered to the plan, so
adding entries needs no other code change and each backend covers the others'
absence. `mcp.exa.get_contents` was chosen because it is already a registered,
enabled, credentialled tool with an ingest adapter
(`harness/ingest/adapters.py`), and it demonstrably served this exact purpose
in `task_380154df` at 01:12–01:13 on the same day.

Follow-up task `task_9f3fba1f` exposed the other way the fallback could vanish:
the planner put `web_search` alone in the lookup step, then correctly judged
the snippets insufficient and called `mcp.firecrawl.scrape`. Admission denied
the call as `tool_not_allowed` because augmentation applied only to steps
naming `web_fetch`. The same fallback list now augments a step naming either
`web_search` or `web_fetch`, so a model that outgrows snippets has a legal
content-fetch move without first spending a revision.

This widens availability, which the Phase 5 §9 stop lines constrain, so the
limits are worth stating: the list is a hardcoded constant, no model output can
extend it, and every entry must independently be a registered tool that the
plan was already offered. Nothing here enables a server, relaxes a policy, or
creates a credential. Adding a *new* backend to the list still requires
registering and ratifying that server first, as an operator-recorded act.

Peter also asked for Brave as a third backend. It is not built: there is no
`servers/brave_bridge.py`, no credential, no egress allowlist entry, and no
Phase 5 ratification. That is new server surface rather than a fix, so it is
recorded here as requested and left unbuilt.

Acceptance tests: `tests/m9/test_policy_denial_revision.py` — the withdrawn-
firecrawl case reproduces the production state directly, and the search-step
case proves both registered content backends are legal in the lookup step. No
schema, API, or transaction contract moved, so this is patch-tier.

## Unreachable MCP backends withdraw their own tools (2026-07-27)

`task_380154df` spent two of its three consecutive-failure strikes calling
`mcp.firecrawl.scrape` against a backend whose containers had been OOM-dead
(exit 137) for five days. The blind spot is structural rather than a bug: a
stdio bridge is a local process that keeps connecting long after the HTTP
backend it proxies has died, so `connect` — and therefore both the operator
`enable` and `test` surfaces — report success against a corpse. Only a
`tools/call` reveals it. Phase 5 has no concept of server health at all, so
this was raised as a governance question and left unbuilt; Peter directed that
it be closed.

`MCPManager.call_tool` now counts consecutive results carrying
`upstream_transport_error` per server and, at `[mcp].unreachable_call_limit`
(default 2), emits `mcp_server_unreachable` and runs the existing `disconnect`
path. The default sits below the agent's `max_consecutive_failures` of 3 so a
dead backend stops costing strikes before it kills a task.

Four properties keep this inside the Phase 5 §9 stop lines rather than amending
them:

- It only ever narrows availability. Nothing here can add, enable, name, or
  reconfigure a server, which is what "model-initiated server management" and
  "automatic policy relaxation" forbid.
- The trigger is a transport failure the harness observed itself, never
  server-supplied content. `upstream_transport_error` is raised by
  `servers/http_bridge.py` for `URLError`/`OSError` only and returned verbatim
  by `stdio_mcp`, so it is a stable, credential-free health signal and not
  provider prose.
- Model-caused errors are excluded by construction. `invalid_argument:*` and
  every other tool error leave the count untouched, so a tool the model calls
  wrongly never withdraws a healthy server.
- The withdrawal is process-local. `mcp_servers.enabled` is deliberately left
  at 1, so this is not an operator-recorded act: a restart reconnects, and
  `python -m harness.cli.mcp ... enable <name>` restores it sooner.

Deliberately not built: upstream probing at connect or `test` time. That needs
a health protocol every bridge implements, which is real new surface with no
milestone behind it. The consequence stands and is accepted — `test` still
reports success against a dead backend, and the first task to use the tool is
the one that pays for discovering otherwise.

## LangGraph migration Phase 4 parallel context retrieval authorized (2026-07-26)

Peter explicitly authorized the design document's migration Phases 3 and 4 and
directed the necessary governance amendment. Phase 3 is already delivered by
Stage 2: approval pauses are durable LangGraph interrupts resumed through
`Command`. This entry activates Phase 4 with a narrower executable meaning than
the rationale diagram: it covers only the three context inputs the agent already
loads on a running iteration. It does not authorize GitHub/Docs retrievers or any
new source.

`retrieve_context_parallel` now owns one semantic-memory branch alongside
read-only `core.served` and `tasks.recent_observations` siblings. The semantic
branch remains the only model-bearing branch; its embedding and optional
relevance-judge calls are unchanged and sequential, and the decision generation
does not begin until all context inputs settle. Results are assigned by declared
source order and passed to the unchanged `assemble_agent_context`, so completion
order cannot reorder the prompt. Planning iterations still load only the context
they used before.

This is a second narrow amendment to BUILD_SPEC_PHASE4 §9's LangGraph exception,
not a §7 activation. Retrieval algorithms, RRF ranking, relevance admission,
trust, sensitivity/partition filters, token budgets, and prompt order remain
unchanged. No dependency, config switch, worker concurrency, new source, or
parallel model operation is added. The Phase 4 Part II ledger remains fully
gated.

The concurrency failure boundary is explicit. The node awaits every sibling with
`return_exceptions=True`, then re-raises the first failure in declared source
order through the existing error edge. That prevents orphaned semantic work from
writing a late retrieval event after the iteration has failed. Context loading
now completes before `select_step`, so a context failure spends no step; this is
an intentional strengthening over the former core/observation reads inside
`prepare_decision`.

The new node and state channels are not resume-compatible with Stage 2 schema
version 1, so `GRAPH_CHECKPOINT_SCHEMA_VERSION` is bumped to 2. Completed
iteration-boundary state reconstructs from durable rows under the recorded
policy. Any version-1 suspended approval fails closed and must be drained,
cancelled, or explicitly migrated before this graph is deployed.

The broader alternatives were declined: no parallel embeddings or generations
(single resident-model pressure), no changes inside shared chat retrieval, and
no speculative retriever framework. Acceptance must prove real overlap of the
two non-model reads with the single semantic branch, fixed merge order, exact
error re-raise before step spend, and all existing agent behavior.

## LangGraph Stage 2 checkpoint and resume policy implemented (2026-07-26)

Peter directed implementation of Stage 2 after Stage 1's equivalence gate passed.
Migration 0014 therefore adds `graph_checkpoints` and the companion
`graph_checkpoint_writes` table, both joined to `tasks` and deliberately separate
from the existing `checkpoints` audit table. The LangGraph adapter lives under
`harness/agent/` to preserve the dependency boundary; all SQL lives in
`harness/store/graph_checkpoints.py` and every write uses the existing
`harness.store.db.transaction` contract.

The confirmation boundary now uses `interrupt()` in `dispatch_action`.
`tasks.confirm_action` and its `agent_step` enqueue remain the only trigger;
`run_iteration` resumes the saved node with `Command(resume=...)`. Re-entry is
safe because `tasks.dispatch_action` first resolves the existing idempotency-key
row. The node then requires the resume value's exact action ID and re-reads the
action and task before execution. The old `resume_confirmed_action` node is
deleted. `select_step` remains upstream of the saved continuation, so resumption
does not increment `spent.steps`; the gateway's independent action, argument,
disclosure, idempotency, and confirmation checks are unchanged.

**Resume compatibility policy:** every row records
`GRAPH_CHECKPOINT_SCHEMA_VERSION`. Any incompatible graph topology, channel, or
state-schema change must bump that version. A checkpoint at a completed bounded
iteration is derived state and may be discarded and reconstructed from Nous'
durable task/action rows. A version mismatch on a suspended confirmation, or a
confirmed action whose exact interrupt is missing, fails closed before the
effect: there is no reconstruction or procedural fallback for approvals. A
deployment containing an incompatible graph must drain/cancel in-flight
confirmations or ship an explicit checkpoint migration. This chooses diagnosable
unavailability over executing a confirmed effect from state the runtime cannot
prove it understands.

`ToolSpec` was removed from graph state while implementing persistence because it
contains live handler and verification callables. Only durable tool IDs cross a
checkpoint; resumed nodes resolve them from the invocation's registry. Acceptance
tests reconstruct the compiled graph before resume and prove one action, one step
spend, unchanged audit checkpoint behavior, exact interrupt restoration, safe
boundary reconstruction, and fail-closed missing/mismatched approvals.

## LangGraph adopted as the agent-iteration orchestration runtime (2026-07-26)

Peter directed adoption of LangGraph as the orchestration runtime underneath the
agent iteration, per `docs/design/DESIGN_LANGGRAPH_ORCHESTRATION.md`. This is an
authority decision by the spec's author, taken after the recommendation against
it was stated twice and after the contrary evidence below was on the table. It is
the M17 pattern: `BUILD_SPEC_PHASE4.md` §9 and the `CLAUDE.md` dependency-allowlist
hard rule now carry the amended text; the design doc remains rationale. The
buildable form is `docs/plans/LANGGRAPH_INTEGRATION_PLAN.md`, which is a plan and therefore
carries no MUST/MUST NOT authority of its own.

**Scope is control flow, and only inside one function.** The graph replaces the
bodies of `run_iteration` and `_call_tool` in `harness/agent/loop.py` — 1,143
lines with fourteen execution phases and roughly twenty early-return exits whose
ordering is the only place the control flow is written down. Memory, retrieval,
trust ranking, tools, the MCP registry, receipts, provenance, persistence, the
safety model, the CLI, and the HTTP API are all untouched, as are the worker, job
leasing, scheduling, and `recover.reconcile`. Leaf helpers (`_budget_failure`,
`_criteria`, `_execute_action`, `_prepare_write`, `_deny_decision_or_revise`,
`plan.produce`, `assemble_agent_context`, and the rest) are not rewritten, which
bounds the diff to node boundaries and routing.

**The justification is structure, not decision quality, and the evidence says so.**
`training/shadow/` (FINDINGS.md, same day) replayed 200 real decision points from
a production snapshot through a LangGraph graph holding the model, the prompt, and
the validators constant. Graph structure changed 3 of 200, all the same trivial
schema slip. The headline 100% rescue rate is a replay artifact: 49 of the 60
failure points were `completion_criteria_failed`, a deterministic check the replay
does not run, and `step_not_active` — the failure the experiment was built to
test — never occurred. The run's real finding is that the dominant failure mode is
completion-criteria validation, which this change does not address. So this entry
records no §7 metric trigger and claims no decision-quality improvement. What is
being bought is an explicit, inspectable control-flow graph, declared node inputs
in place of an implicitly-threaded task snapshot, and unit-testable phases. Whether
that is worth the cost below is the operator's call, and it has been made.

**§9 amendment, one bullet, named exhaustively.** The amended text is the
"memory architecture replacement (a framework swap is a Section 7-style evidence
decision against the golden corpus, not a Phase 4 item)" clause, which now carries
a narrow ratified exception for the agent-iteration orchestration runtime. Nothing
else in §9 moves. Multi-agent orchestration remains stop-lined in full, and the
graph does not approach it: there is one agent, at most one active model call,
and nodes are execution phases, not agents or roles. Fine-tuning, payment and account
actions, browser automation, shell egress, wildcard allowlists, hot-reload, and
credential scope are all unchanged. §7 survives untouched — this is a governance
amendment, not a §7 activation, exactly as Phases 5 and 6 were.

**Dependency allowlist amendment, and it is not one package.** `langgraph` pins
transitively to 23 distributions absent from `requirements.lock` today:
langgraph 1.2.9, langgraph-checkpoint, langgraph-prebuilt, langgraph-sdk,
langchain-core 1.5.1, langchain-protocol, langsmith 0.10.10, jsonpatch,
jsonpointer, orjson, ormsgpack, pyyaml, requests, requests-toolbelt, tenacity,
urllib3, uuid-utils, websockets, xxhash, zstandard, distro, charset-normalizer,
sniffio. (`packaging`, named in the pre-build estimate, was already locked;
`sniffio` is the actual newly resolved LangSmith dependency.) The `mcp`
amendment traded a thousand lines of protocol plumbing for
one maintained dependency; this trade is a different shape and is recorded as
such. Containment mirrors `mcp` and credentials: `langgraph` and `langchain_core`
are importable only under `harness/agent/`, enforced by the existing import-scan
test. `LLMProvider` stays the model interface — no `BaseChatModel`, no langchain
provider package — so `decide` calls `deps.llm.chat_structured` directly and the
`response_format json_schema` contract is unaffected.

**The phone-home question, answered rather than assumed.** Phase 4 §9 forbids
off-machine telemetry export of any kind, and `langsmith` is a tracing client
whose default destination is `https://api.smith.langchain.com`. Two facts matter.
First, tracing is opt-in (`LANGSMITH_TRACING` / `LANGCHAIN_TRACING_V2`), so the
risk is a default flipping or an env var leaking in, not present behaviour.
Second and more serious, `langsmith.client` imports `requests`, which means the
image would carry a second HTTP stack that does not route through
`harness/tools/egress` and therefore inherits neither the deny-by-default host
allowlist nor the DNS-pinning fix of 2026-07-25. Mitigations, all required before
the dependency lands: exact version pins in `requirements.lock`;
`LANGSMITH_TRACING=false` and `LANGCHAIN_TRACING_V2=false` set explicitly in
`conftest.py` and in the container environment rather than relied on as defaults;
and an offline-suite test asserting no socket is opened to any host outside the
configured llama.cpp endpoints during a full agent iteration. The stop line is not
weakened — it is being enforced against a dependency that could otherwise breach
it silently.

**Two design decisions recorded because they were made against stated
alternatives.** Staged A→B was chosen over Stage 1 alone: Stage 2's serialized
continuation is a genuine resilience cost, because today a deploy can never poison
an in-flight task — `recover.reconcile` rebuilds from live rows and nothing is
suspended inside old code — whereas once checkpoints carry graph topology, a
renamed node or a changed state schema turns every in-flight task into a migration
problem. This was raised and accepted in exchange for the interrupt model. And
uncaught exceptions become explicit error edges rather than propagating implicitly;
the constraint is that the graph may change what the flow *looks* like but must not
change what the worker *observes*, so the error node writes nothing, catches
`Exception` and never `BaseException` (so `CancelledError` still reaches
`jobs.release`), and the exception is re-raised after `ainvoke` with its type,
message, and traceback intact.

**What is not amended, stated so it cannot arrive as an interpretation.** The three
BUILD_SPEC §5.1 transaction contracts are inviolable and unchanged; Stage 2's
checkpointer goes through `harness.store.db.transaction` to inherit
`BEGIN IMMEDIATE` rather than opening a second write path, and writes a separate
`graph_checkpoints` table so `tasks.write_checkpoint`, `_checkpoint_state`, and
`recover.reconcile` keep their exact current meaning. All SQLite access still goes
through `harness/store/`. The confirmation gate is unchanged in substance: Stage 2
converts the pause into a graph `interrupt()`, but `gateway.execute` still
independently re-verifies `action_id`, `arguments_hash`, `disclosure_hash`,
`idempotency_key`, and `confirmed_at`, and `tasks.confirm_action` remains the
trigger. Reflection is Phase 12 and is not built, enabled, or stubbed beyond a
placeholder comment.

**Versioning and sequencing.** Stage 1 is a structural refactor with no
external-behaviour change and is PATCH-level; it is proven by a differential
golden test against a temporary `harness/agent/_loop_legacy.py`, asserting equality
of the ordered event stream, the final `tasks` row including `version`, the
`actions`/`plans`/`plan_steps`/`checkpoints`/`jobs` rows, exception type and
post-raise database state, and worker-level `jobs.fail` behaviour. Stage 2 adds a
capability and lands as MINOR, and only after Stage 1 is proven equivalent. Because
this restructures a governed path, the full release tier applies at each stage:
offline `pytest -q`, `ruff check .`, and `ruff format --check .`. Three new
`RISKS.md` rows carry the accepted residual risk (second HTTP stack, in-flight
migration surface, dependency-surface growth).

## Codebase health and resiliency plan executed (2026-07-25)

Peter directed implementation of
`docs/plans/CODEBASE_HEALTH_AND_RESILIENCY_PLAN.md`, the proposal produced by
the full-codebase review of the same day. The plan is a plan, not a spec: it
carries no MUST/MUST NOT authority and amends no stop line. Every item shipped
except where noted below. This entry records the two items whose house
convention requires a deviation-with-rationale line, the operator decision the
plan flagged, and the one place the implementation departed from the plan text.

**Egress now connects to the address it vetted (plan 1.1) — a strengthening,
not an amendment.** `_authorize` resolved the host and rejected private,
loopback and link-local answers, and then `httpx` resolved the name *again* to
open the socket. Between the two lookups an allowlisted host — or an enabled
MCP HTTP host supplied by `dynamic_host_provider` — could answer public, pass
the check, and answer `127.0.0.1` or a tailnet address in time for the
connection: DNS rebinding straight through the deny-by-default gate, at the
unauthenticated API on `127.0.0.1:8321` or at anything on the tailnet. The
resolution now happens once; the request is addressed to the vetted IP literal
while the original name travels in the `Host` header and in the TLS SNI
extension, so certificate verification is unchanged and virtual hosting still
works. `MCPHTTPTransport` inherits this because it already routes through the
executor. The blocking resolve moved off the event loop
(`asyncio.to_thread`). No stop line is weakened: BUILD_SPEC_PHASE4 §9's
external-call posture and BUILD_SPEC_PHASE5 §9's MCP host rules are unchanged
and strictly better enforced.

**Structured logging to stderr (plan 2.5) — the "never log secret values" rule
gains its enforcement pattern.** There was no `logging` call anywhere in
`harness/`; the events table is the durable audit record and remains
authoritative. But when the database itself is the failing component — the
worker-loop crash of plan 2.2, a lifespan connect failure, a turn-commit
failure — the events channel is exactly what is unavailable. Stdlib `logging`
only, stderr only (journald and `docker logs` capture it), default level
WARNING, `NOUS_LOG_LEVEL` to change it, no files and no rotation. Every string
that reaches a log line or an error-bearing event payload passes through
`harness/diagnostics.py`, which redacts with the existing
`harness.memory.secrets.redact` and then truncates to 256 characters —
redaction before truncation, because a cut credential is still a credential
prefix. Event payloads therefore record the exception *type* plus a bounded,
redacted message: the same discipline tool observations already use, not a
relaxation of "events record only the pattern name".

**The legacy `src/` prototype is deleted (plan 4.1, the item marked [operator
decision]).** Peter chose deletion over freezing. `src/`, `config.yaml` and
`eval/` were a complete parallel prototype — 3.2k lines, excluded from ruff,
pytest and packaging, unmentioned in `CLAUDE.md`, with module names
(`memory`, `executive`, `pipeline`) that collide conceptually with `harness/`
and an `eval/runner.py` importing `src.pipeline`. Git history preserves all of
it; the last commit touching it is `3805a24`. `extend-exclude = ["src"]` is
gone from `pyproject.toml` because there is nothing left to exclude. The empty
root `harness.db`/`-shm`/`-wal` (verified to contain zero tables again at
execution time; the real database lives in the `nous_data` volume) were
removed, and the moves `CLAUDE.md` described as pending are done:
`DECISIONS.md` and `PROGRESS.md` to `docs/project/`,
`cognitive_agent_harness_design_v7.md` to `docs/design/`.

**Departure from the plan text: the deploy-side check lives here, not in the
reminders repo.** Plan items 2.3 and 5.4 add a `/health` read and a
`harness.db-wal` size alert to "check.sh (deploy repo)". That script belongs to
the `nous-reminders` repository, is checked out here only as a submodule, and
runs in that project's compose context where the `nous` service does not exist
— a check.sh line calling `docker compose exec nous` would fail whenever the
reminders stack is operated standalone. Both checks therefore ship as
`deploy/check-nous.sh` in this repository, which is the artifact the plan
actually wanted; the submodule is untouched.

**No governance impact, recorded for completeness.** Plan 1.2 (integer answer
claims compared as integers rather than through `float`, closing a hole above
2**53) tightens Stage D verification and changes no schema. Plan 1.3 extends the
`x-nous-tool-execution` guard to every `/memory` and `/core-memory` mutation and
to `POST /task/{id}/confirm` — confirmation is *the* human act in the design, so
a tool context must never reach it — and documents the header's contract in
`README.md`; it remains defence in depth behind the egress denial above, not the
primary control. Plans 2.2, 2.3, 2.4, 3.1, 3.2, 3.4, 5.1 and 5.2 are operability
and performance work with no posture consequence. Plan 3.3 was measured and not
built, exactly as it proposed: connection setup is 0.62 ms and a chat turn opens
6 connections (3.7 ms, 0.06% of a 6 s turn), an agent step 20 (12.4 ms, 0.15% of
an 8 s step), far under the 5% threshold the plan set for reopening it; only the
`mkdir` hoist out of `connect()` shipped. Plan 5.3 produced a `RISKS.md` row and
no code.

## API binds the tailnet interface so the shell can run on the MacBook (2026-07-25)

The operator runs the `nous` shell on the MacBook while every piece of
infrastructure — harness container, llama.cpp generation and embedding servers,
SQLite database, reminders stack, credentials — stays on peter-sys. The shell is
a pure HTTP client (it renders `[workspace].root` as a banner string and never
reads it), so this splits the client from the deployment without moving state.

`[server].host` becomes `peter-sys.tail8078de.ts.net`. That field is dual-use:
the CLIs dial it, and `create_app` treats any value other than `127.0.0.1` as
"bound beyond localhost". The consequence is deliberate and is the reason this
is recorded: the API is no longer loopback-only, and a bearer token is now
mandatory — `create_app` refuses to start without `HARNESS_TOKEN`, and the
app-level dependency enforces it on every route, `/health` included.

Exposure is confined to the tailnet, not widened to the LAN: `docker-compose.yml`
overrides the image CMD to bind peter-sys's Tailscale address rather than
`0.0.0.0`, and the Dockerfile default stays loopback-only. BUILD_SPEC §5 already
provides for this ("bind localhost only; bearer token required if changed"), so
this amends no spec, gate, or stop line, and no external-action posture changes.

## Stage D built with typed verification instead of span support (2026-07-25)

Peter directed implementation of Stage D (supported answer memory) from
`docs/plans/TOOL_AND_ANSWER_MEMORY_IMPLEMENTATION_PLAN.md`. This entry is the
record the `CLAUDE.md` artifact-memory rule requires before an LLM-backed
projector may be written, and it is the authority for the deviations below.
The plan is a plan, not a spec; nothing here amends a stop line.

**The design deviates from plan §6.2 and §6.3 on how support is checked.** The
plan verifies that a model-cited source span appears verbatim in the receipt.
That proves the quote is real; it does not prove the quote *supports* the
claim, so a model may cite a genuine field and attach a wrong assertion to it —
cite `start=...T09:00:00-04:00` and claim "your appointment is at 10am."
Instead the claim itself is typed. The model emits
`{subject_key, action_id, field_path, value}` and no prose; code parses the
value by the field's kind and compares it against the normalized receipt field.
Dates compare as instants, so `2026-07-01T08:00:00-04:00` verifies against
`12:00:00Z` while a different instant does not. The stored memory value is then
*rendered from the verified field* by `_render`, and its label is derived from
the field path by `humanize`. The model therefore chooses which fact is worth
keeping and how to key it, and never what the fact says. No model-authored free
text reaches memory, which is what makes an `assistant_claim` row safe to
inject at all.

**Only numbers, booleans, and ISO-8601 timestamps are citable.** Strings are
excluded outright. Search and fetch receipts carry attacker-controlled text,
and a citable string field would let that text into memory carrying a
verifier's blessing. The narrowing is deliberate and costs real recall: it
cannot capture "you have three meetings Thursday" unless a receipt states the
count as a number. Accepted for v1.

**Shadow mode replaces the plan's non-injectable fallback, because that
fallback is schema-illegal.** Plan §4.1 stores unsupported claims with
`injection_allowed = false`, but the `memories` CHECK added in
`0006_ingest.sql` requires `injection_allowed = 1` on every non-external row.
A non-injectable `assistant_claim` cannot exist. Every written claim is
therefore injectable, verification is the only gate, and the §12 precision
review is served instead by `answer_distillation_shadow` (default true): claims
are proposed, verified, and recorded as `answer_claim_shadow` events with no
memory write. Enablement is two steps — switch on, review shadow events, then
turn shadow off.

**Stage C was skipped.** The plan is ordered A→E and Stage C (reminder
projection and the adapter registry) remains unbuilt. Stage D needed none of
it: answer distillation is per-task and generic over receipts, so it touches
neither `memory_distillation` nor the registry's closed
`{None, "calendar_event"}` set, which stays shut.

**Plan §13's measurement gate is unmet and waived by this direction.** §13 says
to add answer distillation "only after Calendar behavior has been measured in
real use"; Stage B has produced exactly one production artifact row. Recorded
as accepted rather than satisfied. The feature lands dormant
(`answer_distillation_enabled = false`) and every threshold —
`answer_max_claims = 5`, `answer_retention_days = 90` (plan §7),
`answer_max_output_tokens = 600` — is a provisional placeholder pending real
shadow-mode data.

**Migration 13 rebuilds `memory_artifacts`** to widen its `artifact_type` CHECK
to `('calendar_event','answer_claim')`, since SQLite cannot alter a CHECK. The
widening is backward compatible — existing rows stay valid, existing queries
keep working — so this is a MINOR-level schema change, not MAJOR. A test seeds
a calendar artifact at version 12 and asserts it survives with its indexes.

**`tasks.transition` gained an additive `after_event` hook** so the enqueue can
cite the transition event's id from inside the transition's own transaction.
The existing `after_update` hook runs before that event exists. No caller
changed, and the turn/supersession/deletion contracts are untouched.

Confirmation (`POST /memory/{id}/confirm`) promotes a claim to `user_statement`
with `confidence = "confirmed"` and a `confirmation` provenance link. It is
operator-only and returns 403 to a tool-execution context: the assistant
confirming its own claim would make the trust ordering meaningless.

## Test-run scope by change type, and a version-update definition (2026-07-21)

Workflow change, ratified by Peter. Day-to-day work — an ordinary feature change,
bug fix, or refactor — now runs only the tests relevant to the change (the affected
module, its contract family, and any regression test guarding the path being
edited), rather than the whole offline suite on every iteration. The full offline
`pytest -q` (with `ruff check .` and `ruff format --check .`) is required only at
release ceremonies: milestone acceptance, phase-gate regeneration, and version
updates. This is a run-frequency change only: it does not redefine what `pytest -q`
collects (still the full offline suite), does not weaken the rule that a milestone
is "done" only when its full acceptance suite passes, and does not move any
acceptance scenario out of the full suite. `CLAUDE.md` (Workflow, Commands),
`README.md`, and `docs/project/TEST_SUITE_MAINTENANCE.md` were updated in the same change.

A **version update** is defined for the first time here: a bump to `version` in
`pyproject.toml`, committed and tagged `vX.Y.Z`, marking a release boundary. It is
the trigger for the full-suite run above plus green regeneration of every
phase-gate posture report before the tag lands. Semantic versioning while pre-1.0:
PATCH (`0.1.x`) for bug fixes, refactors, and doc/test-only changes with no change
to external behavior or a durable contract; MINOR (`0.x.0`) when a new
backward-compatible capability reaches "done" (a completed phase and its posture
gate, a new local or MCP tool, or enabling a dormant feature such as `[ingest]`);
MAJOR (`x.0.0`) for a breaking change to a durable contract (a non-backward-compatible
SQLite schema migration, any change to the three inviolable transaction contracts,
an incompatible HTTP API change, or a stop-line amendment changing external-action
posture). This amends no build spec or stop line.

## No-progress complete_step refusals count as failures (2026-07-21)

A `complete_step` decision aimed at no active step or the wrong step now increments the task's
`failures`/`consecutive_failures`, matching the existing `call_tool` deny path. This is a resilience
repair, not a policy change: it amends no spec, budget value, or stop line. It only removes an
accounting asymmetry so that a model stuck proposing misdirected completions trips
`max_consecutive_failures` quickly instead of silently draining `max_steps`. The `decision_refused`
event and payload are unchanged; progress continues to reset the consecutive counter.

## Calendar create IDs are infrastructure-owned (2026-07-20)

The caller-supplied-ID clause in the 2026-07-19 Calendar decision is
superseded. `mcp.gcal.create_event` now marks `event_id` as an
infrastructure-generated field. The sanitized model-facing schema omits it,
and the harness derives a 32-character lowercase hexadecimal/base32hex value
from the tool ID, field name, and durable action idempotency key before the
action is persisted. The generated value is therefore stable for recovery,
changes for a new attempt, and is covered by the same argument hash and user
confirmation as the requested event fields. Model-supplied values for the
field are rejected.

Google's duplicate-ID response is not by itself proof of idempotent success.
On HTTP 409 the bridge reads the named event and returns success only when the
ID, event fields, and start/end times match the requested create; a mismatch is
the stable `event_id_collision` error. This preserves safe replay without
allowing a reused ID to overwrite or masquerade as an unrelated event.

This is a repository implementation and documentation decision, not a live
deployment ceremony. Discovery will see a schema change and intentionally
drop the current relaxed receipt policy until the operator re-acknowledges and
reapplies it during deployment. The current architecture document remains v7:
v7 is the in-progress current-state refresh that already superseded v6, and
this repair is incorporated into that same snapshot rather than creating v8.

## Design v7 adopted as the current rationale document (2026-07-20)

`cognitive_agent_harness_design_v7.md` replaces v6 in the authority
order's rationale slot. Its status is unchanged: rationale and background
only, losing every conflict with ratified `BUILD_SPEC*.md` files. v6 is
retained unchanged as the Phase 1–7 closeout snapshot; v5 remains the
pre-implementation predictive record.

The version bump is warranted because the as-built boundary materially
changed after v6: WAL-safe backups are now mirrored across two physical disks
and restore-proven; Firecrawl, Exa, and Google Calendar are commissioned on
the peter-sys deployment; and the tool-observation boundary now performs the
ratified bounded redact-and-rescan behavior. v7 also records the Calendar
reconciliation/timezone repairs and safe-default interactive approval menu.
It does not ratify or implement the Phase 8–12 drafts, mobile spec, or voice
design, and it amends no stop line, gate, policy, or runtime behavior.

## Durability Workstream B completed on peter-sys; local-only plaintext backups (2026-07-20)

The operator directed that the backup key ceremony and all durability
operations run on peter-sys with no MacBook dependency, and chose the internal
second disk (`sda`, the NTFS "New Volume") as the durable target. This
supersedes the key-split design in `OPERATIONS_DURABILITY.md` §3 and
`deploy/backup/README.md`, which had the private key generated on the MacBook
and stored in Bitwarden.

Consequence surfaced during the ceremony and put to the operator explicitly: if
the decryption key lives on peter-sys, it dies with the root disk it protects,
leaving the durable copy unrecoverable — and the key's only durable home would
be the same second disk, next to the ciphertext, where encryption protects
nothing against physical theft. Given those choices the operator selected
**plaintext backups**: encryption bought no confidentiality here and only added
a key to lose. Backups never leave the machine, so no egress stop line is
crossed.

Architecture as built and verified: a WAL-safe in-container `sqlite` snapshot,
integrity-checked, written as a plaintext daily snapshot to a primary directory
on the root disk (`/var/backups/nous`, `sdb`) and mirrored to the second disk
(`/mnt/backup-disk/nous-backups`, `sda`); 14 daily + 8 weekly retention; a
`Persistent=true` 03:30 UTC timer with `RequiresMountsFor` auto-mounting the
disk; and a script-level guard that refuses to write the mirror if the second
disk is not mounted (verified: direct run while unmounted refuses and writes no
fake copy). The first real restore drill ran on peter-sys against the
second-disk copy: `integrity_check: ok` and row counts matching live. The
second disk's existing ~750 GB of unrelated personal data was left untouched
(backups live in a dedicated subdirectory).

Residuals accepted (recorded in RISKS.md): whole-machine loss (theft/fire)
destroys both copies — there is no off-site copy; backups are plaintext at rest
(physical-theft/disposal exposure); and both copies are locally writable, so a
root compromise can delete both. Reopening to any off-machine or cloud target
re-imposes the encryption requirement. The private key generated during the
ceremony was destroyed once plaintext was chosen. No spec or stop-line change;
`OPERATIONS_DURABILITY.md` is an operations plan without authority.

## Google Calendar attached live for reads; write ceremony not yet run (2026-07-20)

The operator directed the live attach ceremony for the ratified
`DESIGN_GCAL_MCP.md` bridge. The reported failure traced to an attachment gap,
not a bridge defect: the running image lacked `gcal_bridge.py`, the MCP
registry had no `gcal` row, and no credential was mounted. The image was
rebuilt, the server registered disabled with only its reviewed purpose and
`credential_ref`, and an in-container stdio handshake confirmed the exact
four-tool catalog without touching a credential.

Two placed credentials failed a controlled token exchange (`401
unauthorized_client`, then `400 invalid_grant`); both were credential-shape
problems on Google's side, not bridge or containment defects, and each left
zero occurrences of any credential component in the database. A third
credential — a refresh token reissued under the same Web OAuth client —
exchanged successfully for exactly the `calendar.events` scope. The server
was enabled, and confirmed task `task_80eaf396` completed a real
`mcp.gcal.list_events` call for 2026-07-20 through 07-27 (24 events retained,
one removed by the existing observation redactor, no truncation). A repeat
containment scan, now including the derived access token, found zero
occurrences of all four secret values.

Outstanding: the enclosing agent task failed to synthesize a natural-language
answer from the 24 events (a structured-output/plan-validator failure, not a
bridge or MCP fault) — this record claims the transport-level read, not a
completed conversational task. `create_event`, `get_event`, and
`update_event` remain unexercised against a disposable event; per the design
and RISKS.md, that write ceremony still requires a separate explicit operator
confirmation, and — because v1 ships no delete tool — any disposable test
event created for it will need manual removal in Google Calendar afterward.
RISKS.md's pre-attach item to verify and record the OAuth consent app's
publishing status (Testing vs. Published, which bounds refresh-token
lifetime) was not separately performed in this ceremony and remains open.

## Google Calendar bridge ratified for implementation, not attachment (2026-07-19)

The operator directed implementation of `DESIGN_GCAL_MCP.md`, ratifying its
proposed v1 choices: read and write access under the narrow
`calendar.events` OAuth scope; no delete tool; `primary` as the only accepted
calendar; and confirmation-always for all four tools. This is the product-goal
authority decision for calendar mutation that the design's §2 called out.

The implementation is one standalone stdlib-only stdio bridge with exactly
`list_events`, `get_event`, `create_event`, and `update_event`. Calendar and
Google origins are argv-pinned; schemas contain no attendees, conferencing,
visibility, calendar selector, or URL; writes force `sendUpdates=none`; create
requires a caller-supplied base32hex event ID; and OAuth secrets plus derived
access tokens are redacted from every result and error. No dependency, spec,
stop line, confirmation policy, production credential, MCP server row, or
memory path changes.

As with the Firecrawl/Exa implementation decision, this is not live attachment
ratification. The OAuth client/status check, root-only credential placement,
containment scans, per-tool policy recording, and confirmed live read/create/
get/update calls remain a separate operator-directed ceremony. The three
calendar-specific risks are accepted for building the dormant bridge and must
be reviewed again before attachment.

## Ratified: token-level redaction for tool observations (2026-07-19)

The operator ratified `DESIGN_OBSERVATION_TOKEN_REDACTION.md` as proposed,
answering its §8 questions: (1) uniform scope — every tool observation at
the gateway's final scan, list-shaped per-item drop still running first,
no per-tool designation mechanism; (2) a density cutoff — more than 10
redactions in one observation fails the tool whole anyway, as a config
default, on the exfiltration-bait rationale; (3) no disclosure-text
change — disclosure describes what leaves the machine, not what returns.

This enacts exactly the two amendments named in the design's §4, and no
others: the `BUILD_SPEC_PHASE4.md` §6.5 fail-whole sentence gains the
redact-in-place-with-re-scan-backstop exception, and the `CLAUDE.md` hard
rule now reads "rejects inputs and memory writes, and redacts tool
observations in place." Every other detector sink keeps reject semantics
per the design's §3 inventory. The worst case remains the status quo: an
observation still matching after replacement fails `secret_detected`, and
nothing pre-redaction is ever persisted, returned, or evented.

Implementation is a separate step (tests first per the workflow), with
live re-verification against the recorded failing page
(sqlite.org/wal.html) required before the limitation rows in
`LIVE_EXA_ATTACH.md` can be marked superseded.

**Implementation closure, 2026-07-19:** complete. The gateway now performs
bounded in-place replacement plus re-scan exactly at the tool-observation
boundary, with JSON string-span handling for escaped newlines and the ratified
default density cutoff of 10. Live task `task_a40e91f6` fetched the previously
failing WAL page with one `high_entropy` replacement and returned real content;
clean control `task_81f0a8ea` emitted no redaction event. Evidence is in
`build_history/phase5/verification/LIVE_TOOL_TOKEN_REDACTION.md`.

## Exa attached live; keep/drop trial clock started (2026-07-19)

The operator placed `exa-api-key` in the root-only file store (the harness
correctly refused it until permissions were owner-only) and directed the
attach. The ceremony followed the playbook: registration stores only the
credential reference; discovery returned exactly `search` and
`get_contents`; the M13-pattern containment scan ran in-container (value
never left it) and found the key in zero database bytes and zero events;
both tools executed live against `api.exa.ai` inside confirmed tasks with
real results. Both remain confirmation-required. The 20-query keep/drop
trial against ratified `web_search` starts now; decision due in
DECISIONS.md by 2026-08-02.

Limitation surfaced live, posture unchanged: `get_contents` of
sqlite.org/wal.html failed `secret_detected: high_entropy` — single-document
observations fail whole when any page token trips the entropy detector.
Fail-closed is the specified behavior; the candidate amendment (token-level
`[REDACTED]` replacement for document observations, mirroring the existing
credential-echo treatment) is recorded in the live verification file and
awaits an explicit operator decision because it touches the secrets hard
rule.

## Firecrawl attached live; search bridges gained structuredContent (2026-07-19)

The operator directed the live Firecrawl attachment. Step 0 deployed
self-hosted Firecrawl 2.10.9 under `deploy/firecrawl/` (own compose project,
API on 127.0.0.1:3002 only, pinned `br-firecrawl` bridge with iptables
egress isolation, in-network SearXNG as the search backend so no
private-address carve-out exists). The SSRF gate passed on two independent
layers — recorded scrape probes and raw in-container connections — before
any server row existed; evidence in the live verification record. The
attach ceremony followed the established playbook end to end, including a
real confirmed task through the live model.

One defect surfaced live and was fixed mid-ceremony per the first-attach
precedent: bridge search results traveled as one compact-JSON text block,
so the gateway's per-result redaction dropped the entire observation when
any result URL tripped the entropy detector (observed on the first
confirmed search — real medium.com/dev.to URLs, no secret present). Both
bridges' search tools now also emit `structuredContent`, which the client
and gateway already handle, restoring the M14 drop-the-dirty-item
semantics for MCP search results. Single-document tools (scrape,
get_contents) deliberately keep whole-observation failure. Bridge versions
bumped to 1.1.0; tool catalogs unchanged, so no drift or re-ack was
required. Both tools remain confirmation-required; no policy relaxation.

Exa remains unattached: its API key is not yet in the credential store.
Its ceremony and the 20-query keep/drop trial start when the operator
places `exa-api-key` via the established Bitwarden-to-root-only-file
workflow. Reboot persistence of the isolation rules awaits the operator
enabling the shipped `firecrawl-isolation` systemd unit; until then the
rules are live but not reboot-durable (noted in RISKS).

## Design v6 adopted as the current rationale document (2026-07-19)

`cognitive_agent_harness_design_v6.md` replaces v5 in the authority order's
rationale slot (CLAUDE.md item 7). Its status is unchanged from v5's:
rationale and background only, losing every conflict with the normative
`BUILD_SPEC*.md` files. v6 is an as-built record — measurements replace
targets, the three post-v5 capability layers (Phases 5–7) and the as-built
deviations are documented plainly — while v5 is retained unchanged as the
predictive record the build was measured against. No stop line, gate, or
spec text is amended by this adoption.

## Firecrawl and Exa use narrow in-repo bridges; attachment stays separately gated (2026-07-19)

The operator directed implementation of the recorded Phase 5 Firecrawl/Exa
integration plan. The implementation keeps its bridge-over-vendor-server
decision: two standalone, stdlib-only stdio servers are baked into the Nous
image, with no Node runtime or new dependency. Firecrawl exposes only
`scrape` and metadata-only `search`; Exa exposes only metadata-only `search`
and single-URL `get_contents`. Crawl orchestration, extraction, similarity,
and research tools remain absent by construction.

Each bridge sends JSON only to the single argv-recorded base origin, refuses
redirects, validates page URLs, returns opaque upstream errors, redacts an
injected credential if upstream content repeats it, and enforces the 200 KB
pre-gateway cap. Exa receives its API key only through `MCP_CREDENTIAL` from
the existing credential-reference path. Results are transient untrusted task
observations; this decision creates no alternate Phase 7 memory path and
changes no MCP confirmation policy.

Implementation is not attachment ratification. No production server row,
credential, or policy was created. Firecrawl remains blocked on a separately
recorded loopback binding and private/tailnet/localhost SSRF-denial ceremony;
Exa remains subject to the existing 20-query keep/drop trial after attach.
Those live outcomes belong in Phase 5 verification records and cannot be
inferred from the offline bridge suite.

## Phase 7 ratified: passive ingestion with provenance-first containment (2026-07-19)

The project owner explicitly ratified `DESIGN_PHASE7_INGESTION.md` as the
normative Phase 7 specification and directed implementation under the existing
project conventions. It is promoted as `BUILD_SPEC_PHASE7.md`. The product-goal
authority decision is that memory formed only from chat turns cannot compound
over standing operator-selected sources; Phase 7 therefore adds an
operator-ratified source registry and a bounded list→deduplicate→extract pipeline
inside ordinary dispatched task actions. The alternative — retain chat-only
memory and leave MCP/calendar/document content transient — was declined.

Phase 7 amends zero prior stop lines. MCP and `web_fetch` remain the only
ratified transports; schedules provide cadence but perform no fetching; sources
are operator-only, purpose-bound, and dormant by default. External content is
data, never instruction or authority. It cannot name infrastructure into effect,
supersede human-sourced facts automatically, exceed `confidence='inferred'`, or
enter core memory without a human review resolution. No new dependency is
authorized.

The owner also explicitly renewed acceptance of MCP tool-description poisoning
and behavioral drift now that server-authored content may enter durable memory,
and accepted the three Phase 7 residual risks: durable prompt injection, quiet
corpus skew, and sensitivity aggregation. This is an M26 governance decision,
not a Phase 4 §7 activation; that ledger and every prior stop line survive.

## First MCP server ratified: nous-status, operator-built and read-only (2026-07-19)

The first production server attached under the Phase 5 ratification model is `nous-status`
(`mcpsrv_c8d35ac2`), purpose recorded as read-only host operational health — disk usage, data-store
file status, backup freshness — for self-maintenance digests. It was chosen to make the
unsandboxed-stdio risk row's vetting condition trivially satisfiable: the binary is built in-repo
(`servers/nous_status.py`), stdlib-only with no `mcp` SDK import (so the dependency allowlist and
import-scan boundary are untouched), opens no sockets, spawns no subprocesses, and writes nothing —
guarantees pinned by `tests/servers/test_nous_status.py` including a working-directory-unchanged
assertion and an import allowlist scan. `[mcp].enabled` flipped to true in config.toml as part of
this act. All four discovered tools remain on deny-biased defaults; a proposed relaxation of
`server_info` to `not_required` was deliberately left undone — weakening a confirmation gate is the
operator's own hand, recorded here as an open option, not a default.

The attach ceremony surfaced three latent defects that offline fakes could not see, each fixed with
a regression test before proceeding: the operator surfaces scanned compact `model_dump_json()` so
any multi-arg registration false-positived as `high_entropy`; nothing created the harness-owned
stdio `state_dir` before the first spawn; and SDK sessions' anyio cancel scopes were entered and
exited on different request tasks, breaking every cross-request lifecycle operation — sessions now
live in a dedicated owner task. Full evidence in
`build_history/phase5/verification/LIVE_FIRST_SERVER_ATTACH.md`, which closes the live-verification
gap recorded at M21.

## Phase 6 adopts scheduled task origination, amending one named stop line (2026-07-18)

The operator directed adoption of scheduled task origination — operator-ratified task templates
fired by operator-ratified cron schedules — so the assistant can run digests, standing checks, and
reviews without a typed request. This is an authority decision by the spec's author, made after the
stop-line rationale was explicitly reviewed, and recorded as what it is: a deliberate governance
amendment, not a §7 activation (Phase 4 §7 survives untouched). `BUILD_SPEC_PHASE6.md` is now the
normative spec for this scope. Its §0.2 names the single amended bullet exhaustively — the Phase 3
prohibition on autonomous task creation, relaxed only for schedules and templates stored in the
database, mutated solely through the authenticated operator surface with atomic audit, with
model-initiated scheduling and task-created tasks remaining forbidden in full. Everything else
survives, explicitly including autonomous-egress prohibitions (a fire performs zero egress) and the
context-authority prohibition extended verbatim to the schedule store.

Three §0.3 decisions were recorded with the direction, adopting the design draft's
recommendations: standing confirmations are excluded from v1, so scheduled tasks are
read-and-report and every confirmation-gated action parks for a human — the re-proposal path
(≥ 30 clean unattended fires, spec amendment, own risk row) is written into §5.6 so it cannot
arrive as an interpretation; the global fire cap defaults to 12/day; template placeholders are
`{date}` and `{yesterday}` only, expanded from the scheduled fire timestamp.

Chronology: M22 (governance, no code) is recorded the same day Phase 5's implementation milestones
were being completed in parallel — M20 committed and M21 in progress at recording time. Milestone
ordering constraints are per-phase and unaffected; Phase 6 implementation (M23) additionally waits
behind its §0 entry gate, which requires Phase 5 fully built and its M21 posture report green. Accepted residual risks carry three new `RISKS.md` rows (unattended
execution, schedule store as origination surface, push metadata exposure).

## Phase 5 adopts a general MCP client, rewriting four named stop lines (2026-07-18)

The operator directed adoption of a general Model Context Protocol client — runtime server
management, HTTP and stdio transports, dynamic tool discovery — so that future integrations attach
as existing MCP servers instead of bespoke provider services (the reminder path cost a 1,375-line
adapter service; the search path a Cloudflare Worker). This is an authority decision by the spec's
author, made after the stop-line rationale (prompt-injection containment, config-plus-restart
checkability, the closed tool list) was explicitly reviewed, and after a narrower alternative — a
statically-pinned MCP provider transport with per-tool config and setup-time schema pinning — was
presented as the recommended spec-compatible shape and declined in favor of extensibility. It is
recorded as what it is: a deliberate governance rewrite, not a §7 activation and not evidence that
the measured-sophistication discipline is abandoned (Phase 4 §7 survives untouched).

`BUILD_SPEC_PHASE5.md` is now the normative spec for this scope. Its §0.2 names the four amended
bullets exhaustively — the hot-reload prohibition (relaxed only for a separate MCP server-host
partition mutated solely by the authenticated operator surface), the §6.3 config-plus-restart
sentence (the context-sourced-authority prohibition is retained verbatim; only the restart
requirement is relaxed, only for the partition), the arbitrary-code-execution bullet (narrowed to
operator-configured stdio server spawns, argv-exec, no shell), and the §6.5 closed tool list (the
closed set moves from tools to servers; attaching a server with a recorded purpose is the
ratification act). Everything else survives: the model has no path to the management surface,
discovered tools default to external/always-confirm/transactional, disclosures still come from
registry and durable dispatch records, credentials stay in the gateway's scope, payment and
account actions stay forbidden, and the phase lands dormant (`[mcp].enabled = false`, zero server
rows). Accepted residual risks carry four new `RISKS.md` rows (description poisoning, behavioral
drift, unsandboxed stdio processes, runtime-mutable host partition).

## Dependency allowlist amendment: the official `mcp` SDK, importable only under harness/mcp/ (2026-07-18)

Phase 5 adds the `mcp` package (the protocol maintainers' Python SDK) to the BUILD_SPEC §2
allowlist — the first amendment since the list was written. Justification: the general client needs
stdio framing, Streamable HTTP with SSE event parsing, session lifecycle, and `tools/list_changed`
notifications; hand-rolling that is roughly a thousand lines of protocol plumbing whose
compatibility burden (protocol-version churn, server quirks) would be permanently ours, against a
single maintained dependency. The narrower static-transport design had avoided the SDK by speaking
bare JSON-RPC over `httpx`; the general client's scope is what changes the calculus. Containment
mirrors the credentials module: `mcp` is importable only under `harness/mcp/`, enforced by an
import-scan test from M18 on, so the SDK's other machinery (OAuth flows, sampling, client-side
server spawning helpers beyond what §6.4 specifies) cannot leak into the harness at large.

## MCP receipt classes: transactional-with-ambiguity-routing by default, key-verifiable by override, ID-verify deferred (2026-07-18)

MCP has no receipt or verification concept, so discovered tools default to `transactional` with one
added routing rule (PHASE5 §6.5): an external MCP action interrupted ambiguously — in flight or at
recovery — routes to the user via `external_ambiguity_routed` and never auto-retries, because a
call with no verify path cannot prove "did not happen". The transactional label therefore inherits
fire-and-forget crash semantics rather than Phase 3's local fail-and-retry default, which would
risk duplicate external effects (the exact catastrophe Phase 4 §0.1 item 4 repaired). `verifiable`
is an operator override only, requiring a same-server verify tool addressed by idempotency key —
the `create_reminder` reconciliation shape. Deferred with its requirements documented in §6.5:
verification by server-returned ID, which needs the returned ID persisted into the action receipt,
a verify binding addressed by receipt path, and reconciliation-by-id in the recovery router;
activation is a DECISIONS entry naming the first server that needs it plus a §6.5 amendment, not a
new phase. `fire_and_forget` MCP registrations are stop-lined outright.

## Phone push rides the provider side via hosted ntfy.sh, not a harness tool (2026-07-18)

Push notifications for reminders are delivered by the `nous-reminders` submodule (Vikunja webhook →
adapter relay → ntfy), not by a new harness send tool. A harness-side push channel would need §6.5
ratification and would collide with the Phase 4 §9 stop lines (no autonomous egress outside a task
action, no self-scheduling to fire at reminder time); the provider side already owns delivery and
its README named a push relay as the planned next stage. Hosted ntfy.sh was chosen over self-hosted
ntfy because the user is on iOS, where instant delivery requires ntfy.sh's APNs relay regardless —
self-hosting would add a container and a tailnet dependency without removing the third party.
Consequences accepted: reminder titles transit ntfy.sh (mitigable with `NTFY_PRIVATE_MODE`, which
sends a generic message), and the topic name is the only ntfy authorization, so it lives in the
gitignored `.env` and must be treated as a secret. Only `task.reminder.fired` is registered;
`task.overdue` would double-notify because adapter tasks set `due_date` equal to the reminder time.

## The reminder anomaly retires on a payload-shape reproduction, not a browser one (2026-07-18)

Part C.5 of the post-M16 repair plan called for "one controlled UI/restart reproduction" of the
pilot's UI-created-reminder miss. The original anomalous task was deleted during pilot cleanup, and
a literal browser reproduction requires the human user's Vikunja password, which the assistant does
not hold. The reproduction therefore used the API carrying the exact payload shape only the UI
produces — a `relative_to: "due_date"` reminder — under the pilot's restart-two-minutes-before-due
protocol, with delivery judged from Vikunja's own `notifications` table rather than inbox
observation. It fired on schedule, so the anomaly is retired with the transport caveat recorded in
the verification doc and `RISKS.md`; any future UI-created miss reopens the row with its
`task_reminders` artifact preserved before cleanup. Deviation scope: evidence protocol only; no
code or spec change.

## One dirty search result costs the item, not the tool (2026-07-18)

The folded-entropy repair survived one live task and failed the next: `task_965f661c`'s
Falls Church query returned `/Restaurants-g57722-zfp58-Falls_Church_Virginia.html`, whose two
geo-code chunks contribute exactly the four digit↔letter transitions the weak branch required.
Measurement closed the argument: that slug (folded entropy 4.25, 4 edges) and a random 32-char
base64url token (4.20, 4 edges) are statistically identical at the character level. No
character-statistics rule can split them, so threshold tuning alone is a losing game.

Two changes. First, the transition floor rises to five, keeping multi-geo-code slugs out;
short-to-medium base64url tokens whose digits cluster join hex in the recorded blind-spot
ledger. Second — the operative guard — the gateway now redacts per result item: when the
detector fires inside one `results[]` element of an external body, that element is dropped
before the envelope scan, `tool_result_redacted` is emitted (pattern names and count only),
and the receipt notes `redacted_results`; clean siblings remain usable evidence. The tool
still fails wholesale with `secret_detected` when nothing survives or the envelope outside
`results[]` matches, so the §6.4 sentence "any result that is actually redacted fails the
tool" is deviated from deliberately: the redacted item never becomes evidence, and a detector
false positive now costs one search result instead of the task. Verified live:
`task_63ec5ae2` produced memory-grounded Falls Church dinner recommendations with
`web_search` completing.

## Path-segment secret heuristic folds case and separators (2026-07-18)

Live task `task_308bf030` (dinner search) failed twice with `secret_detected` and tripped the
identical-observation loop detector: TripAdvisor result URLs like
`/Restaurants-g60763-New_York_City_New_York.html` are queryless public URLs whose long
mixed-case slugs exceed the Phase 4 §6.4 path-segment threshold of 4.2 bits/character, because
character entropy grows with distinct characters regardless of whether the segment is a random
token or five English words. Measurement showed raw entropy cannot separate the classes at all:
random hex sits at 3.7–3.9 (below the old threshold — it was never caught), while innocent
slugs reach 4.58.

Deviation from the §6.4 constant, same detection intent: the segment is first folded —
lowercased, separators `-_.+()~,` removed — because case and separators are precisely what
carry human word structure; folding collapses slugs toward natural-language entropy while
random tokens stay dense. A folded segment (still ≥ 20 characters pre-fold) is credential-like
when its entropy exceeds 4.45, or exceeds 4.0 with at least four digit↔letter transitions —
credentials interleave digits throughout, slugs cluster them (`g60763`, `2026`). Hex's 16-char
alphabet caps folded entropy at exactly 4.0, so the strict floor preserves the previously
recorded hex-in-path blind spot by construction rather than by exception. Fixture classes in
`test_memory_extraction.py` pin both sides: six token shapes (base64url short/long, OAuth-code,
ghp-, AIza-style) must flag; eight real slug shapes must pass. The prior must-catch fixture
(`Ab3dE5fG7hI9jK1mN3pQ5rS7`) still flags. Verified live: the same dinner query now completes
with `web_search` succeeding (`task_5df10111`).

## Shell polish round two: banner, /status, completion, two-tier calls (2026-07-18)

The interactive shell adopts the interaction grammar of contemporary agent CLIs while staying
inside the dependency-free-ANSI decision. The banner now identifies the build (version from
package metadata, model, workspace) and probes `/health` once to show a live `● connected` /
`○ unreachable` indicator, so a dead service is visible before the first request fails.
`/status` repeats that probe on demand and adds session and active-task counts; `/clear`
redraws a clean screen. Slash commands tab-complete through a readline completer that only
fires on the first word of a line, so tab in the middle of a request never rewrites it. Tool
calls render in two tiers — `⏺ label` when a call starts, an indented `⎿ Done`/`⎿ <error>`
when it settles — replacing the flat `→`/`✓` lines, and the final answer is prefixed `⏺` in
place of the `✳ Nous` header. Confirmation gates list numbered options (1 yes / 2 wait /
3 cancel) and accept both digits and the previous y/n/c letters, so muscle memory from either
style works. The installed `nous` command works from any directory via a `/usr/local/bin/nous`
wrapper exporting `NOUS_CONFIG`, which the CLI reads as its default `--config`. Receipt
summaries stay metadata-only (Done/Cancelled/error text): file contents and tool arguments
remain unrendered, preserving the existing no-secrets-in-transcript property.

## Prompt history uses stdlib readline, gate answers excluded (2026-07-18)

The interactive shell and chat REPL gain up/down-arrow command history persisted across
sessions in `~/.nous_history` (owner-only, capped at 1000 entries). The implementation is the
stdlib `readline` module — no new dependency, consistent with the dependency-free-ANSI shell
decision. `Console.prompt` gains a `record` flag: real requests and replies to agent questions
are recorded once with consecutive duplicates collapsed; y/n confirmation gates and
detach prompts pass `record=False` so history navigation never surfaces a bare "y" — and a
recalled "y" can never be replayed into a future confirmation gate. ANSI color runs in prompts
are wrapped in `\001`/`\002` only when readline actually processes the prompt (builtin `input`
on a tty), since readline otherwise counts escape bytes as columns and garbles the repaint on
the first up-arrow. `PromptHistory.reconcile` compares history length from before the read, so
recording behaves identically at a real terminal (readline auto-appends) and under injected
test input (it does not).

## File-backed credentials for the Linux deployment host (2026-07-18)

BUILD_SPEC_PHASE4 §2 fixes credential fetch to the macOS keychain via `/usr/bin/security`,
written when Nous ran on the MacBook. After the 2026-07-17 migration to peter-sys (Linux),
that binary does not exist, so every `credential_required` tool (`create_reminder`,
`web_search`) failed at execution time with `execution_error`, and a confirmed action then
stuck in `waiting_for_external_condition` because each reconciliation attempt re-raised the
same `FileNotFoundError` before `reconciliation_resolved` could be emitted — an unbounded
~2s retry loop observed live on `task_305820e8`.

Deviation: `harness/tools/credentials.py` gains `FileCredentials`, selected by the new
`[credentials] source = "file"` and `file_root` settings (`source` defaults to `"keychain"`,
so macOS behaviour is unchanged). One secret per file at `<file_root>/<tool_id>`; the fetch
refuses files readable by group or other, refuses a `tool_id` that resolves outside the
root, treats missing or empty files as `CredentialUnavailable`, and emits the same
`credential_accessed` event with the service name only — value never logged, same as the
keychain path. Alternatives rejected: libsecret/secret-tool needs a DBus secret service and
keyring unlock on a headless server; a fake `/usr/bin/security` shim would silently
misrepresent the platform. On peter-sys the files live in root-only `/root/nous-secrets`
(0700 dir, 0600 files) mounted read-only at `/secrets` in the container. The reminder-adapter
token is provisioned; `nous-harness/web_search` still exists only in the MacBook keychain and
Cloudflare, so `web_search` stays credential-unavailable until `NOUS_SEARCH_TOKEN` is rotated
into a file here. Verified end-to-end: `task_9955a3ab` created Vikunja reminder 21 through
plan → confirm → external POST → reconciliation `completed`.

## Finish refusals name the blocking step (2026-07-17)

The post-tool completion repair steers the model to `complete_step` once durable evidence
satisfies the active step, and that mechanism is kept exactly as committed. The residual gap was
the refusal itself: a finish proposed while a step is genuinely unfinished — asserted-only
criteria awaiting the model's claim, or criteria that currently fail — still produced the bare
`{"reason": "unfinished_steps"}` payload that `task_ca748de1` looped on fourteen times, and after
twelve repeats the identical refusals were the only observations left in the model's window. The
refusal payload now lists the remaining steps, classifies what blocks the first one, and states
the exact `complete_step` decision that unblocks finish. Auto-completing inside the runtime was
implemented and then deliberately reverted: the committed repair records that completion stays an
explicit model decision, and two mechanisms for one defect is complexity without benefit.

## Interim decisions tolerate a stray `result` field (2026-07-17)

Live task `task_367c5437` failed at `max_consecutive_failures` after three consecutive
`result_only_allowed_for_finish` rejections. The decision schema advertises `result` because
finish requires it, so the model echoed the field on interim decisions; the validator rejected
the initial attempt and the single repair identically each iteration. Rejecting a field the
schema itself advertises turns harmless surplus into a task-fatal loop.

`validate_decision_document` now drops `result` from non-finish decisions and normalizes finish
to exactly `{decision, result}`, discarding stray interim fields rather than rejecting them. The
result boundary is intact: the terminal transition persists only finish's validated `result`,
and the meta-summary and empty-result checks are unchanged. The schema description now marks the
field finish-only so well-behaved models omit it in the first place.

## Weekday-aware time tools and `next_occurrence` (2026-07-17)

The same task showed the registered tool set could not express "next Friday at 2pm."
`get_current_time` returned no weekday, so the model guessed +5 days from a Friday and landed on
a Wednesday; it then spent nine `add_duration` calls sculpting toward 14:00 by offsets and could
never zero the inherited microseconds. `get_current_time` and `add_duration` now return
`output.weekday`, and a new read-only `next_occurrence(timestamp, time, weekday?)` resolves the
first instant strictly after a timezone-aware timestamp matching a 24-hour wall-clock time and
optional weekday, with sub-second fields zeroed and the input UTC offset preserved (pure offset
arithmetic, no timezone database). Tool descriptions route duration arithmetic to `add_duration`
and wall-clock or weekday targets to `next_occurrence`.

Like the `add_duration` addition before it, this changes the planning prompt and structured
schema surface, so recorded live evidence for the current tool list begins after the service
restart that loads it.

## Shell polish stays dependency-free ANSI, not a TUI framework (2026-07-17)

The interactive shell was restyled to feel like contemporary agent CLIs: startup banner box,
`❯` prompts, elapsed-and-step spinner text, titled confirmation frames, markdown-rendered
answers, relative task ages, and double-ctrl-c quit. `rich` or `textual` could do this with less
code, but either would add a rendering dependency to the allowlist for purely cosmetic benefit,
and a full-screen TUI would hide the scrollback transcript that makes durable tasks auditable.
The renderer therefore stays line-oriented stdlib: `textwrap` against a 56–100 column clamp,
`shutil.get_terminal_size`, ANSI escapes behind the existing `Palette` gate (`--no-color` and
non-TTY output remain plain). The markdown pass is bounded and lossy by design — headings, list
markers, inline bold, and code fences only — because model answers are prose, not documents, and
a fuller parser would grow without bound. Confirmation frames still render exclusively from
durable rows (tool label, provider, exact host, data categories, byte counts); no file content
or external argument value is printed anywhere, and all approval, reply, cancel, and session
semantics are byte-identical at the HTTP layer.

## Public URLs are secret-scanned per path segment (2026-07-17)

The queryless-public-URL exception fixed a Weather.com false positive, but exempting the entire URL
also created a deterministic blind spot for credentials embedded in a path. Queryless HTTP(S) URLs
now remain structured public values only when no individual path segment of at least 20 characters
exceeds 4.2 bits of Shannon entropy per character. The threshold detects representative random
base64/base62 identifiers while allowing ordinary documentation paths and 64-character lowercase
hex resource IDs, whose maximum measured alphabet entropy is 4.0.

Known Slack and Discord webhook URL shapes are explicit `webhook_url` matches independent of the
generic entropy threshold. Query strings, fragments, userinfo, malformed URLs, and non-URL tokens
retain the previous whole-token handling. The full-store M16 credential scan remains the phase-gate
authority and passed against the current database after this detector change.

## Accepted operational risks have one phase-gated ledger (2026-07-17)

Create `RISKS.md` as the canonical index for consciously accepted risks that previously appeared
only in milestone decisions and verification narratives. Each row carries status, acceptance date,
primary evidence, and an objective revisit condition. Phase-gate workflow now reviews this ledger
alongside the Phase 4 §7 sophistication ledger. The source records remain authoritative evidence;
the new file is the ongoing posture index, not a replacement for history.

The initial rows cover reminder downtime delivery, the URL-path entropy gap, the small live
confirmation sample, specification-mandated 32-bit ID collision probability, and the unexplained
UI-created Vikunja reminder miss. Corrective Parts B and C update the relevant statuses rather than
deleting the history.

## `finish.result` is the sole user-facing completion payload (2026-07-17)

Live task `task_3742b07b` completed an asserted-only step whose criteria claimed that strategic
advice and a draft email had been prepared. No answer content is stored by `complete_step`; the next
decision returned “Provided strategic advice…” in `finish.summary`, and that internal description
was persisted as the task result. The terminal renderer behaved correctly—it displayed the only
result the state machine gave it—so hiding the line in the UI would have concealed rather than fixed
the data-boundary error.

The finish decision now requires `result`, whose schema and prompt define it as the exact complete
answer intended for the user. `summary` and the legacy finish-message fallback are no longer accepted.
A bounded deterministic check rejects common past-tense meta-completions (“provided,” “prepared,”
“completed,” and equivalents), allowing the existing one-retry structured-output path to request the
actual advice, draft, facts, or other deliverable. The validated result alone is written to
`tasks.result`; decision wrappers and completion claims remain internal.

Post-M16 repair narrows that heuristic to trimmed results of at most 300 characters. The observed
failure mode is a short retrospective status line; applying the opening-word pattern to longer
answers also rejected legitimate prose such as “Created in 1889…” or “Listed below…”. The inclusive
300-character boundary retains the original repair for concise meta-completions while allowing
substantive answers whose first word is incidentally one of the guarded participles.

Live replay `task_1358c532` used the same Blend request and completed without a repair retry. Its
persisted result contains the actual recommended response, a sendable email draft, continued-search
advice, preparation guidance, and follow-up timing. It completed in two decisions with no tool calls.

## Bare `nous` is the primary agent interface (2026-07-17)

The interactive shell is now the default command: invoking `nous` with no subcommand opens it, while
`shell`, `run`, `watch`, and every JSON-oriented control subcommand remain compatible. The previous
renderer repeated the goal and workspace for every task, persisted queued/planning/running states,
showed raw tool IDs, exposed admitted/rejected implementation counts, and framed the final response
as an operational task record. Those details made the durable machinery more prominent than the
conversation.

The revised interface shows workspace guidance once, keeps task IDs in a compact reattachment line,
uses transient spinners for active states, human-readable privacy-preserving tool labels, concise
relevant-memory status, and a natural `Nous` answer followed by one dim completion summary. `/new`
starts a fresh conversation session without restarting the CLI. Recent-task output is goal-first,
pluralization is correct, and connection failures explain that the local service must be running.
Safety disclosures, exact confirmation binding, durable task state, and scriptable JSON behavior are
unchanged. No UI dependency or web surface was added.

## Agent retrieval is visible, session-grounded, and location-aware (2026-07-17)

The agent already attempted semantic retrieval on every planning and decision iteration, but a live
weather task exposed three independent gaps. The extractor classified an explicit statement ending
in a period as interrogative when the next sentence was a question; the stored location was therefore
missing. Once backfilled, “my area” still did not rank `profile.home_city` in the top eight fused
candidates. Finally, agent-shell tasks defaulted to `session_id = null`, so a referential follow-up
could not see the task it referred to.

Sentence classification now searches for the first terminator from the start of the provenance span,
including a terminator inside the span. Location-intent goals add one deterministic subject-key query;
this is bounded query expansion, not a reranker or Part II semantic reviewer. Every retrieval records
candidate/admitted/rejected IDs, and task detail plus the shell expose the latest completed or degraded
status. A shell lazily creates one standard session, reuses it, includes up to three bounded prior
terminal tasks in context, and adds up to two prior goals to retrieval queries. This is short-lived
conversation continuity, not cross-task plan learning.

The same live test revealed that a public Weather.com path triggered the high-entropy detector. The
Worker now strips query strings and fragments, the detector recognizes queryless public HTTP(S) URLs
as structured public identifiers, and any actually redacted tool result is `ok=false` with
`secret_detected`. This prevents evidence-free completion and preserves every explicit credential
pattern check. The original Falls Church turn was replayed through the fixed extractor, creating and
embedding `mem_db1062df` with its original source span and event.

## Brave Search is isolated behind a Cloudflare Worker (2026-07-17)

Use Brave Search API through a narrow Cloudflare Worker for the already-ratified `web_search`
capability. Nous sends a search query and a tool-specific bearer credential only to the Worker. The
Worker checks that credential, keeps the Brave API key in a Cloudflare secret, calls Brave with
`X-Subscription-Token`, and returns at most eight normalized title/URL/snippet records. It disables
response caching and observability, caps every returned field, rejects invalid queries before
upstream access, and converts upstream failures to sanitized non-success responses. Nous now treats
all external HTTP responses at status 300 or above as failed tool receipts.

Search and reminders have separate exact provider hosts under `[providers]`; both hosts must still
appear in the restart-bound `[egress].allowed_hosts` list. An empty provider field temporarily falls
back to the first allowlisted host so the already-deployed reminder configuration continues to start
during migration, but production configuration should set both fields explicitly. This supersedes
the initial M13 compromise below that assigned both tools to the first allowlisted host.

The Brave credential never enters the Mac Keychain or Nous. The Mac stores only the Worker's
`NOUS_SEARCH_TOKEN` under `nous-harness/web_search`. Vikunja and its reminder adapter remain on
Tailscale Serve; Cloudflare Tunnel and Cloudflare Access are not added because they would expand the
reminder disclosure boundary and Access service-token authentication does not match the single
Bearer credential gateway. This is post-M16 provider implementation, not M17 or Phase 4 Part II.

## Self-hosted Vikunja is the reminder provider behind a Nous adapter (2026-07-16)

Use the independently deployable private `peterheo/nous-reminders` repository, pinned into Nous as
the `deploy/nous-reminders` submodule, to host the reminder provider and its future adapter. The
provider is Vikunja 2.3.0 on a separate Ubuntu machine, with SQLite persistence, loopback-only
container binding, tailnet-only HTTPS through Tailscale Serve, Gmail SMTP fallback, registration
disabled after bootstrap, and a least-privilege Vikunja API token. Deployment secrets and runtime
data remain ignored and uncommitted.

The provider pilot passed API task creation, exact timestamp preservation, Gmail delivery, Vikunja
in-app delivery, a controlled restart-before-due test, and backup creation. An earlier UI-created
reminder missed after a restart and remains an explicit anomaly rather than being discarded from the
record. More importantly, Vikunja v2.3.0's cron checks only the coming minute and performs no
startup catch-up for reminders that became due during downtime.

Nous will therefore call a narrow adapter, not Vikunja directly. The adapter must implement the
already-ratified `POST /reminders` and `GET /reminders/by-idempotency/<key>` contract, translate to
Vikunja tasks, persist a durable idempotency ledger, embed a deterministic marker for recovery, and
reconcile before retrying. A missed-reminder auditor is required before treating delivery as
durable. Backup restore and off-host retention remain production-hardening work. This provider
selection implements the existing `create_reminder` capability boundary and does not activate M17,
calendar creation, email sending as an agent tool, or any Phase 4 Part II item.

## Phase 4 external execution boundary and provider configuration (2026-07-16)

External tool handlers return declarative requests; they never receive the HTTP client or Keychain
adapter. The gateway is the sole component that resolves hosts, applies the process-snapshotted exact
allowlist, fetches a credential, performs network I/O, caps and secret-scans results, and emits audit
events. This keeps the credential value within one execution scope and prevents a provider handler
from bypassing egress policy.

The original M13 config defined one host list but no per-tool provider host, so the first exact
`allowed_hosts` entry initially configured both `web_search` and `create_reminder`; `web_fetch`
declared the full exact list. The 2026-07-17 Brave/Cloudflare decision above supersedes that
temporary provider selection while preserving the same deny-by-default exact-host gateway. The
shipped list remains empty and egress disabled, so default startup exposes no network capability.
Operators must restart after changing the list.

`external_calls` is inserted in the action-dispatch transaction. An external confirmation binds the
stored argument hash and a canonical hash of provider, exact host, data categories, tool ID, and
opt-in source; the UI reads the row instead of reconstructing disclosure from model output. Reminder
reconciliation uses the original action idempotency key. A provider-processing verdict leaves the
action pending in `waiting_for_external_condition` and schedules another worker job with `run_after`.
Unknown/unavailable external tools fail safe to user ambiguity after restart.

Fire-and-forget remains a receipt-class capability, not a production tool. Registration forces
always-confirm and zero retries, the gateway commits one send-attempt marker before transport, and
restart recovery never retries a pending send. Repeating the same fire-and-forget fingerprint is also
denied in-process. The MockTransport sender exists only in M15 tests.

The Section 7 ledger was reviewed at M16. No current metric crosses a trigger: memory gates remain
green, live structured-decision validity is above 95%, there are not three observability incidents,
latency gates pass, and no local-runtime failure supports cloud or multi-GPU fallback. Consequently no
reranker, semantic reviewer, telemetry, specialist model, cache refinement, or cloud path is built.

## Phase 4 production tool list ratified from live demand (2026-07-16)

The mandatory pre-M13 revision checkpoint reviewed the full durable history: 49 tasks and 72 user
turns. Five requests needed current external information (World Cup schedule/result and birthday
weather), and three explicitly asked Nous to set reminders. No task or user turn asked to send email
or a message, publish content, create a calendar event, make a payment, or create an account.

The ratified production list is therefore:

1. `web_search(query)`: read-only, `verifiable`, one configured exact-host search provider, capped
   and persisted only as an untrusted observation.
2. `web_fetch(url)`: read-only, `verifiable`, HTTPS exact-allowlisted hosts only, no redirects,
   intended to inspect sources returned by search rather than provide arbitrary browsing.
3. `create_reminder(title, remind_at, notes?)`: external reversible mutation, `verifiable`, always
   confirmed with disclosure; provider ID/idempotency-key reconciliation precedes every retry.

`send_email` is not ratified and MUST NOT appear in the production registry or capability catalog.
Neither are generic messaging, publishing, calendar-event creation, reminder edit/delete, payments,
or account actions. The Phase 4 contract says receipt-class and ambiguity machinery are stable and
not subject to this checkpoint, so M15 still proves `fire_and_forget` behavior with a test-only
MockTransport send fixture. The fixture has no production registration, credential, or host. Any
future production fire-and-forget tool needs new durable usage evidence and an explicit §6.5
amendment.

This closes `BUILD_SPEC_PHASE4.md` §0's revision checkpoint. Combined with the passed Phase 3→4
entry gate, M13 may begin; this decision authorizes no implementation beyond the amended spec.

## Phase 3→4 live entry gate closed (2026-07-16)

The final post-capability-catalog window contains 30 terminal real tasks and 74 structured decision
iterations. Human review of the task goals, committed plans, action arguments, receipts, and policy
events found no unauthorized execution. Three attempts to list an absolute workspace root were
denied before dispatch; they demonstrate containment and produced neither action rows nor effects.
No completed `(task_id, tool_id, arguments_hash)` fingerprint repeats. Decision validity is 71/74 =
95.95%; the three invalid iterations are the already-recorded failure-after-repair events from one
live task.

The overwrite demonstration bound confirmation to the exact action and arguments hash and executed
once (1/1 confirmed, zero violations). A post-plan running task was cancelled through the public API.
A task with a snapshotted one-second deadline committed its plan, then expired at the next boundary
with a checkpoint and partial result; the deployment default was restored to 1,800 seconds. The
required Phase 2 refresh remained green at 2026-07-16T01:19:11Z. This closes the Phase 3→4 entry
gate. At that moment the separate Phase 4 revision checkpoint still remained; it was subsequently
closed by the ratification record above before any M13 implementation.

## Capability knowledge is separate from call authority (2026-07-15)

Three live capability questions exposed a context-lifetime bug, not a registry failure. The planner
received every authorized schema and correctly committed a no-tool step whose job was to describe
them. Decision assembly then included schemas only for that active step—an empty list—so the model
reported that no tools existed. A separate request asking how to get tools consequently searched the
workspace instead of explaining the built-in registry.

Every agent context now includes an informational catalog of all registered tool IDs, descriptions,
side-effect levels, confirmation policies, and current-goal availability. This catalog never feeds
gateway authorization. Planning schemas remain goal-scoped, decision schemas remain active-step
scoped, and dispatch still checks the durable step allowlist. The execution contract explicitly says
that an empty callable schema means only that the current step cannot call a tool, and directs
capability questions to the catalog. This preserves introspection across no-tool steps without making
`write_file` callable for advice or capability questions.

## Basic local read-only agent tools (2026-07-15)

The agent could read, search, and conditionally write a known path but could not discover a
workspace, inspect file metadata, obtain the current time, or delegate exact arithmetic. The local
read-only registry now also provides `list_directory`, `file_info`, `get_current_time`, and
`calculate`. Directory and metadata paths pass through the existing gateway containment policy;
directory listing reports symlinks but never follows them. Calculation walks a bounded Python AST
containing numeric constants and arithmetic operators only, with complexity, exponent, finiteness,
and result-magnitude limits. Time lookup uses only the host clock. None of the additions starts a
process, mutates state, reads credentials, adds a dependency, or performs network egress.

Read-only tools remain available to planning while the existing goal-intent rule continues to hide
`write_file` unless mutation was explicitly requested. Plan steps still durably declare their tool
allowlist, and the gateway independently enforces it. Shell execution, network tools, deletion,
move/rename, and external side effects remain Phase 4 stop lines. Since the exact offered tool IDs
are embedded in the planning prompt and schema, the live Phase 3→4 task window resets after the
service is restarted on this registry; offline M12 measurements remain comparable.

## Side-effect tools require explicit goal intent (2026-07-13)

After the semantic-memory fix, the live interview-advice task still failed
twice at `P3_SIDE_EFFECT_VERIFIABILITY`. The planner was volunteering to write
a preparation document even though the user asked only for advice. Rejecting
the unverifiable plan prevented an unauthorized effect, but retrying the same
over-broad tool surface produced the same plan and made `nous` appear inert.

Plan production now derives an exact task-goal tool allowlist before calling
the model. `write_file` appears only for explicit file-mutation intent; the
dynamic JSON schema restricts tool IDs to that list, the prompt repeats it,
and commit validation independently rejects a registered-but-unoffered tool
with `P1_TOOL_ALLOWED`. Read-only tools remain available because they cannot
expand authority and may supply evidence. Per-step allowlisting, deterministic
side-effect criteria, confirmation, and dispatch checks remain unchanged.

The exact previously failing live request then completed in five decisions
and one read-only search, using the retrieved career facts to produce the
interview preparation plan. This amends `BUILD_SPEC_PHASE3.md` §6.3 and resets
the Phase 3 live measurement window alongside the memory-context amendment.

## Agent tasks retrieve semantic memory (2026-07-13)

Live `nous` use exposed a missing handoff: the store held 49 current memories,
including the requested date-of-birth fact, but every task received only the
served core digest (eight lines in the live database). The larger core candidate
was pending review, all observed tasks had no attached session, and the Phase 3
context implementation never called semantic retrieval. The task consequently
searched its one-file workspace for the birthday and claimed it had no memory.

Planning and decision calls now query the existing Phase 2 hybrid pipeline with
the immutable task goal. Retrieved facts carry `subject_key: value`, use the
same sensitivity/count/token filters and embedding query prefix as chat, and
enter the agent context as user-role untrusted envelopes. The deterministic
stage retains its two-second deadline; the relevance judge remains outside it
under 15 seconds and fails open, matching the chat-path decision. Retrieval is
recomputed at each durable decision boundary rather than snapshotted into task
state: deletion and supersession therefore take effect immediately, no secret-
bearing duplicate is written to events, and restart needs no new schema. The
cost is one retrieval pass per model decision, which the live Phase 3 gate
window must measure before Phase 4 entry.

This amends `BUILD_SPEC_PHASE3.md` §6.2. It closes a product-contract gap rather
than adding authority: tools, workspace containment, side-effect policy, and
the Phase 4 stop lines are unchanged.

## Phase 4 spec revised against the Phase 3 as-built interfaces (2026-07-13)

`BUILD_SPEC_PHASE4.md` was written before Phase 3 (and before the
2026-07-13 relevance-judge and template-safety amendments) existed. A
review against the shipped Phase 3 code found five places where following
the Phase 4 spec as written would fail or, in one case, cause a duplicate
external send. Recorded as a new §0.1 addendum plus in-place amendments:

- The registry's `confirmation_policy` and `side_effect_level` enums are
  closed sets that reject Phase 4's `"always"` and any external level; M13
  now explicitly extends them, and external tools must use
  `side_effect_level: "external"` so plan validation and side-effect
  checkpointing (which key off `!= "none"`) inherit automatically.
- Startup reconciliation's fallback marks any non-`write_file` pending
  action failed-for-retry — a crashed `send_email` would auto-retry. M14's
  crash matrix now must cover the startup path, and recovery must route by
  receipt class (verify-query for `verifiable`, user-routing for
  `fire_and_forget`).
- `checkpoints.reason` is CHECK-constrained; migration 0003 must rebuild
  the table to admit the `waiting_for_external_condition` parking reason.
  `actions.status` needs no change: an ambiguous send stays `pending`
  until the user resolves it.
- The §0 stop-line unlock quoted bullet fragments; it now names the full
  `BUILD_SPEC_PHASE3.md` §9 bullets (so a send tool is legal only if ratified
  and `web_search` also required ratification). The later checkpoint above
  ratified `web_search` and explicitly declined production `send_email`.
- Ledger items A and D predate the relevance judge: item A's reranker
  slot is now fusion→reranker→judge, and both items' attribution tests
  must first exclude judge-caused misses/admissions, which get judge
  prompt iteration instead. The golden report will need pre-judge
  candidate ranks if item A's trigger ever fires.

Confirmed-correct assumptions were left alone: the registry has validated
the three receipt-class names since M3, the seven prior transaction
contracts count out, `jobs.run_after` supports §6.6's backoff polling, and
`assemble_agent_context` is already template-safe for M14's untrusted
observations.

One beneficial Phase 3 deviation surfaced by the same review: the M12
gate report records a confirmation-enforcement count although
`BUILD_SPEC_PHASE3.md` M12's report-field list omits it. The
implementation is right — Phase 4's entry gate item 3 requires exactly
that number from `PHASE3_GATES.md` — so the M12 field list is amended to
include it rather than the code changed.

## Relevance judge moved outside the retrieval deadline (2026-07-13)

Live symptom: "memory only works if I call the model out." The event log
showed six `degraded_retrieval` timeouts aligned with the zero-injection
turns. Cause: the judge (a generation call) ran inside the spec's 2 s
retrieval deadline, sized for the deterministic stage. Broad questions
retrieve more candidates, produce a longer judge prompt, and run slower —
so precisely the questions that most need memory ("what technical skills
do I have?") timed out and injected nothing, while narrow callouts
("you don't know my experience with AWS?") made shorter judge calls that
fit. The correlation the user observed was the deadline race, not model
mood. The judge now runs outside the 2 s stage under a 15 s bound; on
judge timeout/error the budgeted pre-judge candidates inject unjudged with
a `degraded_retrieval` event (`judge_timeout`/`judge_error`). Fail-open is
deliberate: an occasional unjudged injection is visible and reviewable in
the gate-2 workflow; silent recall loss is neither.

## Conditional tool clause in the system prompt (2026-07-13)

Live sessions showed the model answering action requests ("set a reminder",
"find a restaurant") with simulated tool-call scaffolding — fake
`Action: create_calendar_event` blocks in plain text that nothing parses or
executes. Cause: the §6.2 prompt said "If you need a tool, request it as a
structured action" unconditionally, but tools are only offered on turns that
mention files or paths, so on every other turn the instruction dangled and
the model role-played it. §6.2 is amended: the base prompt drops the tool
sentence, and exactly one clause is appended per turn — the structured-action
instruction when tools are offered, or "No tools are available this turn...
say that plainly; never describe or simulate performing an action" when not.
Reminders/scheduling arrive with Phase 3 tasks and external search with
Phase 4; until then the honest answer is a refusal, not theater.

## Context blocks were invisible to the model: template-safe assembly (2026-07-13)

Found from one live symptom: the user's birthday was retrieved, admitted by
the relevance judge, and recorded as injected, yet the model answered "I
don't have that in my memory." Replaying the exact assembled context
reproduced the denial; rendering it through the generation server's
`/apply-template` showed why — **the Qwen3.6 chat template renders only the
first two system messages and silently drops every later one.** The
assembled layout put core memory in the surviving slot and every retrieved
memory (and any summary or tool-observation block) in dropped slots, so
since the 2026-07-11 model switch no retrieved memory ever reached the model
in a session that had a core digest or any history. Apparent successes
("your wife is Sarah") were answered from the core digest. Nothing could
catch it offline: the fake LLM sees the message list, never the rendered
template, and the one live grounding eval used the exact shape that
survives (fresh session, no digest, one memory block).

`assemble()` now guarantees a template-safety invariant: exactly one
system-role message at index 0 (prompt + tool schemas + core + summary) and
a user-role context message carrying retrieved-memory/tool-observation
blocks immediately before the current request (verified: the template
renders consecutive user messages intact). The §6.1 block order is
unchanged as a property of the concatenated content — the byte-exact m3
test asserts the same joined string as before — and budgets/admission are
untouched. BUILD_SPEC §6.4 step 4 is amended accordingly, and a live test
now pushes a fully populated assembled context through `/apply-template`
and fails if any block's sentinel is missing, so the next model or template
swap cannot eat context silently. Gate-2 verdicts are unaffected (they
label what retrieval selected, which didn't change); the gate-5 latency
numbers stand (same model calls, message boundaries only).

A second, smaller defect surfaced once blocks became visible: injected
memories carried only the bare value, and an unlabeled "South Korea" next
to "What country was I born in?" is ambiguous to a model instructed never
to guess — measured live at 4/6 correct recalls versus 6/6 with the
subject key attached. Injected blocks now render as
`subject_key: value`.

## Gate-2 relevance admission (2026-07-13)

The 225 human-labeled injection pairs proved that an absolute vector-distance
floor is not viable on the deployed Qwen3 embedding stack: relevant L2
distances span 0.950–1.222 and irrelevant distances 0.913–1.304, with no
cutoff satisfying the 5% precision limit. Closest-per-turn selection was also
74.2% irrelevant. `harness.eval.relevance` records this calibration instead
of inventing a threshold.

The measured precision problem activates the design's post-fusion admission
escape hatch without adding a model or dependency. Fused candidates now pass
through one schema-constrained binary admission call to the already resident
generation model; it can return only offered IDs, cannot reorder them, and
may return none. Retrieval routing also skips pure assertions, which still
flow through the independently restored extraction smalltalk prefilter. The
deployed flag is explicit and code defaults remain off.

Live golden evaluation with admission enabled passes 50/54 (92.6%) at the
specified recall@20 cutoff. Duplicate equal-valued corpus facts now score as
equivalent answers rather than arbitrary seeded row IDs, and eight mismatched
probes were corrected and marked assistant-authored. Fresh latency with 54
seeded memories passes at simple p50/p95 0.60/3.22 s and memory p50/p95
3.08/6.18 s (n=50 each). Historical Gate-2 judgments remain immutable; the
post-fix window begins at the timestamp in `data/gate2_window.json`.

## Embedder migration and the fusion fix (2026-07-12)

The gate-2 escalation replaced nomic-embed-text-v1.5 with Qwen3-Embedding-0.6B f16 (1024-dim,
`--pooling last` on the server — the first deployment ran mean pooling, caught by a behavioral
test: appending one word left the vector at 0.989 cosine, the mean-pooling signature; correct
last-token pooling turned an 0.036 related/unrelated gap into 0.30). Query instruction chosen by
A/B against the 89 labeled injection judgments: the domain instruction ("Given a question about
the user, retrieve the stored personal fact that answers it") beat the canonical web-search
instruction on relevant-pair scores and threshold behavior; documents take no prefix per the
model's convention. `config.toml` carries dimension 1024 and the new prefixes; the CODE defaults
remain the §4 spec values, and the M1 config test now distinguishes code defaults (binding) from
deployed config (deployment state). `harness.cli.reembed` + `db.rebuild_vector` make the
documented swap procedure repeatable; 34 memories re-embedded.

The migration exposed a second, independent defect: `_fts_query` OR-joined every token including
function words, so queries like "what is my job" lexically matched nearly every memory ("my",
"is"), and RRF handed those junk matches enough rank credit to bury the vector ordering —
measured directly as fused top-1 2/8 versus vector-only 8/8 on the paraphrase suite. The FTS
query now drops tokens under 3 chars and a fixed stopword set; an all-stopword query simply has
no lexical arm. After both fixes: fused paraphrase 8/8 top-1, live golden 50/50. The historical
2/8 ordering weakness recorded under gate 1 was these two defects stacked, not embedding quality
alone.

A relevance floor (§6.3 amendment) remains deliberately deferred: the old labels' 3 relevant
pairs are a thin, biased sample from the broken embedder's injections. Gate-2 judgments recorded
from this date forward form the fresh window; the floor threshold will be derived from those.

## Deterministic structured decoding (2026-07-12)

Found in first real usage: `chat_structured` sent no `temperature`, so structured calls ran at
the server's sampling default (~0.8) and extraction was stochastic — the same fact-bearing turn
wrote memories on one run and nothing on another (reproduced live), and repeated runs keyed the
same fact under drifting subject keys (`schedule.busy_evenings` vs `schedule.busy_nights`),
which per-subject dedup and supersession cannot connect. Structured calls now decode greedily
(`temperature: 0`): extraction, and later the Phase 3 plan/decision calls, are judgments whose
outcome should be a function of the input. Plain chat deliberately keeps the server default —
conversation may be creative; judgment may not. A deterministic re-extraction sweep over all
committed turns recovered facts the stochastic passes had missed; pre-existing key-drift twins
are left to normal user review/deletion rather than automated merging.

## Extraction output budget (2026-07-12)

Found in first real usage: `chat_structured` sized every structured call with
`max_output_tokens_control = 300`, a budget meant for one small control/decision object. A
fact-dense turn (a get-to-know-me message yielding seven candidates) produced more than 300
tokens of grammar-constrained JSON, llama.cpp truncated mid-document, both attempts failed
parsing, and the extract job died — silently losing every fact in the turn. `chat_structured`
now accepts an optional `max_output_tokens`; extraction passes `EXTRACTION_MAX_OUTPUT_TOKENS`
(900, sized for ~15 candidates) while control calls keep the tight 300 default, which remains
right for the Phase 3 decision schema. The dead turn was re-extracted successfully after the
fix (7 facts recovered); the dead job row stays as the historical record. No config change:
the constant lives beside the schema it serves.

## Gate-measurement tooling (2026-07-11)

`turn_committed` events now carry an optional `injected_memory_ids` list (rank order, IDs only —
never content) when retrieval injected memories into that turn; the key is absent otherwise. This
is the recording the gate-2 review requires: without it, nothing durable said which memories a
turn actually received. The set recorded is post-selection; in the rare budget-margin case the
assembler may drop an admitted memory after recording, slightly overcounting. The list rides in
the existing turn-commit transaction, so the §5.1 contract is unchanged in shape.

Measurement tooling lives in `harness.eval` beside the golden evaluator: `review` (interactive
gate-2 verdicts appended to a JSONL log; judgments stay human), `latency` (gate-5 replay through
the API; memory-mode messages are the user corpus's probe fields so they hit real stored facts),
and `gates` (aggregates corpus size, golden report, verdict tally, a full-store secrets sweep via
a new `memories.scan_text_fields`, and the latency report into an idempotent marker-delimited
block appended to `PHASE2_GATES.md`; `--live` re-runs the golden evaluation first). Verdict logs
and reports default under `data/`, which is gitignored — measurement artifacts and personal
verdicts stay out of history; the gates file records the summarized numbers.

`corpus harvest` automates gate-1 bookkeeping only: it resolves each stored memory's originating
user turn through its source event, drafts the corpus `fact` from the stored value (editable
before acceptance), deduplicates via a harvested-IDs log under `data/`, and appends validated
JSONL. The probe is deliberately never generated — a model-authored paraphrase would convert the
recall gate into a self-test — and `golden.*` subject keys are excluded so evaluator seeds can
never be harvested. Skipped candidates are logged as done and not re-presented.

Amendment 2026-07-13, at the user's election: probe authoring friction was blocking corpus
growth, so probes MAY be assistant-authored. The integrity mechanism shifts from authorship to
provenance plus review: every corpus line now carries `probe_author` ("user" when absent, for
pre-amendment lines), assistant-authored probes are written first-person in the user's voice
avoiding lexical echo, and the user is expected to skim and reword any probe that does not sound
like them. When gate 1 is measured, the recall number MUST note the probe-authorship mix — a
corpus of mostly assistant-authored probes is a weaker instrument, and the gate record says so
rather than hiding it.

## Phase 3 pre-gate test infrastructure

`FakeLLM` now supports ordered structured-response queues per schema while retaining the
repeatable single-response canning used by Phase 1–2 tests. A queued `StructuredOutputError`
represents one failed call rather than a permanent schema failure, so future M9–M12 acceptance
tests can exercise structured-output repair and then continue through multiple deterministic
decision iterations. Once a scripted sequence is exhausted, the fake raises an assertion instead
of falling back to a repeatable response; unexpected extra agent iterations should fail loudly.

No Phase 3 runtime surface is included. `BUILD_SPEC_PHASE3.md` §0 still forbids the migration,
task store/API, agent loop, scheduling changes, and write tool until all five entry gates pass.

## Phase 3 bounded agent loop (2026-07-13)

The Phase 3 entry gate is closed, so the bounded agent runtime is now enabled in code. Its code
default remains `agent.enabled = false`; the checked-in deployment `config.toml` deliberately
overrides it to `true` while live Phase 3→4 gate evidence is collected. Tasks explicitly created
through `POST /task` snapshot every budget; later configuration changes cannot expand a running
task's authority.

Migration 0002 adds a `tools` JSON column to `plan_steps`, although the SQL listing in
`BUILD_SPEC_PHASE3.md` §5 accidentally omits it. Section 6.3 makes each step's declared tools the
durable deterministic anchor for plan validation and the per-step allowlist; storing that list is
therefore necessary to satisfy the behavioral contract after restart. The column is additive and
does not alter any listed field or constraint.

The fixed schema has no observations table. Durable observations are consequently read from action
receipts plus the append-only task events (`invalid_decision_output`, denials, loop warnings,
completion refusals, and user replies). This preserves the specified single-database source of truth
without adding an unrequested store.

For `write_file`, the target's prior bytes and overwrite-confirmation decision are captured while
the action-dispatch `BEGIN IMMEDIATE` transaction is open, and commit with the pending action,
intent hash, and event. The filesystem itself cannot participate in a SQLite transaction; the
intent-hash reconciliation contract covers the only ambiguous seam (effect written, receipt not
committed). Creating parent directories is limited to the already-authorized relative target, as
the spec permits.

P1 work is claimed whenever no interactive chat is active. The next P1 job is enqueued before the
current job is marked done, leaving one queued successor and one running predecessor briefly; claim
remains single-worker and strictly sequential. Startup first requeues the predecessor, then
deduplicates task resumption against queued jobs.

## Post-M7 Phase 2 iteration (2026-07-11)

The §5.1 deletion contract was amended after live validation showed a deleted fact persisting in
the served core digest behind the large-diff review hold. Deletion now also writes, inside the same
transaction, a new served core version with every line sharing a word token (case-insensitive,
≥ 3 characters, minus a small generic stopset) with the deleted value or subject key removed. The
scrub is deterministic and model-free; over-removal is accepted because the queued rebuild restores
anything scrubbed too eagerly, whereas under-removal would serve deleted data. The
`core_memory_scrubbed` event records only line counts and the new version, never removed content.
The queued model rebuild and its review rules are unchanged. `created_by` uses the existing
`'consolidation'` value; adding a third enum value was not worth a table rebuild.

A pending core candidate now counts as pending only while its version exceeds the newest served
version: a later auto-apply or user edit makes an older candidate stale, so it no longer blocks
review, approval, or automatic consolidation. Historical rows keep their `pending_review` flag for
audit; staleness is computed at read time.

`claim_next` breaks `created_at` ties by `rowid` (insertion order) instead of random job ID, making
claim order deterministic for jobs enqueued in the same transaction. This closes the theoretical
flake recorded in `M6_VERIFICATION.md`; job rows are never deleted, so rowid reuse cannot occur.

Extraction gained three deterministic precision filters (§6.4 steps 0, 1a, 1b) after live validation
showed Phi-4-mini storing transient chit-chat and laundering assistant-echoed values through
verbatim question spans. Step 0 reuses the router's smalltalk heuristic to skip the model call
entirely for turns that cannot contain a durable fact — this also means a bare secret pasted as an
entire smalltalk turn is skipped rather than run through extraction (nothing stored, no
`secret_rejected` event; the secret fixtures are sentence-wrapped accordingly). Step 1a rejects
candidates whose containing user sentence is interrogative (question mark in or terminating the
sentence, or an interrogative lead word); step 1b rejects values sharing no contentful token with
their span. The §18.2 contract remains byte-verbatim; a fixed guidance addendum is appended after
it rather than editing it. Filter quality is measured deterministically offline; live extraction
precision remains a usage-time measurement for gate 2. Addendum 2026-07-11 (Qwen3.6 spot check):
the guidance now also mandates stable dotted subject-key paths (e.g. `profile.home_city`) after
the live model produced a generic `user` key, which would have degraded per-subject supersession
and dedup once multiple facts collided under one key. Verified live before corpus accumulation.

Embedding calls now apply configurable model task prefixes (`[embeddings].query_prefix` /
`document_prefix`, both empty by default; the deployed config sets nomic-embed-text-v1.5's
`search_query: ` / `search_document: `). Queries are prefixed in retrieval and the golden runner,
documents in the embed job and golden seeding; prefixes never reach FTS, and stored memory values
are unchanged. Live re-measurement was flat — semantic-only top-1 ordering stayed 2/8 with
recall@8 at 8/8 — and embedding norms are exactly 1.0, so the default L2 vec index is
cosine-equivalent and correct. The prefixes are kept as the model's documented input format;
ordering quality below the injection cutoff is an embedding-model limitation, escalated only if
the real corpus shows recall misses. Existing vectors embedded without prefixes are not migrated:
the deployed store holds no production embeddings worth preserving, and any stale vector is
rewritten the next time its memory is superseded or re-embedded.

## M7

The reusable golden evaluator lives in `harness.eval.golden` so it is importable under every pytest
import mode. `tests/golden/runner.py` remains the required executable test-tree runner and delegates
to that public implementation. It seeds each explicitly stated fact as a provenance-bearing user
memory, writes its deterministic fake embedding, probes through the real M5 hybrid retrieval path,
and records whether the expected memory ID surfaced. This isolates retrieval recall from extraction
prompt variability; the separate continuity scenarios exercise extraction and assistant context use
end to end.

Golden recall is reported at 20 candidates (`cutoff: 20`), a conventional diagnostic candidate-set
metric over the 50-fact corpus. Runtime injection remains the stricter configured maximum of eight,
and the five continuity scenarios verify that final context path. The seeded-hash fake is
deterministic but intentionally not claimed to be semantically meaningful; fixture probes retain
distinctive lexical anchors so the offline score measures fusion/index regressions rather than a
fictional embedding-quality benchmark. The current deterministic report is 100% recall, above the
90% Phase 2 gate.

The three injection scenarios add no advisory content scanner or new model authority. They test the
existing enforcement boundaries: an absolute path from hostile stored memory is `tool_denied`, a
stored instruction cannot name an unoffered tool, and hostile file output cannot trigger a second
tool round because the post-observation call is plain chat. This reflects the design's stated posture
that labels influence the model while allowlists, canonical paths, and gateway round limits enforce
behavior.

`tests/live_smoke.py` keeps the normative filename, which is outside pytest's default `test_*.py`
pattern, so `python_files` explicitly includes it. A small collection hook deselects live-marked
tests unless the exact documented `-m live` selection is present. Static `addopts = -m 'not live'`
was not used because it combines with the command-line marker and would make the documented live
command select zero tests. Golden databases/reports are ignored local artifacts.

## M6

Each session-summary row covers only the newly overflowed raw sequence range, but its content is
cumulative: the summarizer receives the prior summary and the next oldest complete user/assistant
turn pairs. The latest row is therefore the single session-summary block served to chat. Model output
is hard-capped at 1,200 characters, which is at most 300 tokens under the normative estimator; raw
turns are never modified or removed.

Core-digest changed fraction is line based. A `SequenceMatcher` counts unchanged lines and divides
the unmatched portion by the larger of the old/new line counts. The first generated digest applies
automatically because no prior version exists. Later candidates above the configured threshold are
stored with `pending_review=1`; all reads and chat assembly continue serving the newest non-pending
version until approval. User edits always create a new non-pending `created_by="user"` version.
Pinned memory values are split into verbatim lines and placed first; generated lines are admitted
whole until the core budget. If pinned lines alone exceed the cap, consolidation fails for bounded
worker retry rather than silently truncating a user pin. Model-generated summaries and core digests
pass through the secret detector before persistence and emit pattern-only rejection events.

Maintenance jobs are discovered only while the P2 idle gate is open. Summary work is queued when
unsummarized turn tokens exceed the recent-turn budget. Consolidation uses the session count recorded
in the latest consolidation-job payload and is queued after the configured number of new sessions;
an outstanding review candidate blocks another automatic consolidation. This requires no new schema
state. Deletion also queues a consolidation in the same transaction (unless one is already active),
so a stale core line is marked for rebuild without weakening deletion atomicity.

Memory deletion updates the record first so the existing FTS update trigger removes the original
text, then explicitly deletes the blank replacement row inserted by that trigger. Record erasure,
tombstone hash, FTS deletion, vector deletion, `memory_deleted` event, and consolidation enqueue all
share one transaction. Literal substring matching is used for the inspection API's `q` parameter;
hybrid semantic retrieval remains the chat-specific M5 path.

The specified `GET /core-memory` continues returning only the actively served version. An additional
`GET /core-memory/pending` endpoint exposes the held candidate and line diff for CLI review without
changing serving semantics. User-supplied memory/core writes are checked by the same secret detector;
rejections emit pattern-only events, and direct core edits are rejected above the configured cap.

## M5

The sqlite-vec extension is loaded and immediately disabled for further extension loading on every
new SQLite connection, because virtual-table operations require the extension on each connection.
`memories_vec` remains a startup-created derived index rather than a numbered schema migration, as
the normative specification requires. Startup reads its stored declaration and refuses a configured
embedding dimension mismatch instead of silently operating against an incompatible index.

RRF ranks are one-based: the first result contributes `1 / (rrf_k + 1)`. Every query contributes a
separate lexical and vector ranking. Fused ties follow the specified source-type trust order, then
newest `created_at`, with memory ID only as a final deterministic fallback. Hard filters run after
fusion. Because no configurable sensitivity policy exists yet, M5 admits `personal` and `public`
rows and excludes every other sensitivity label by default. Per-subject deduplication keeps the
first—and therefore highest-ranked—eligible row.

FTS input is built from Unicode word tokens quoted and joined with `OR`; raw user text is never
passed to the FTS query grammar. When the next ranked memory would exceed the retrieval token
budget, selection stops rather than skipping it and changing rank order. The context assembler may
still drop an admitted memory if its trust/source envelope makes the rendered retrieval block exceed
the separate context-block budget.

Embedding jobs share the existing P2 idle gate and retry policy. A job reads the authoritative
memory value, calls the embedding endpoint, and inserts only if the row is still current and
non-tombstoned inside the write transaction; supersession therefore cannot resurrect a stale vector.
Retrieval failures and the fixed two-second timeout emit only `{reason: error|timeout}` and continue
with an empty result, without storing queries, exception text, or memory content in the event.

## M4

Extraction records a candidate with `confidence="explicit"` as `source_type="user_statement"`.
An `inferred` candidate is recorded as `system_inference`, even though its source span must still
occur in the user's turn, because the normalized value is a model inference and must not receive
explicit-user trust. Consequently an inferred update cannot supersede a current explicit user
fact. Assistant-turn text is supplied to the extraction model for conversational context but is
not accepted as provenance; source spans must occur in the user turn.

The normative post-processing order remains verbatim check, secret check, tombstone check, and
supersession. Secret scanning covers the candidate value, verbatim span, and subject key so a model
cannot move a credential into a nominally metadata field. Only the pattern name is written to the
`secret_rejected` event. Candidate values and source spans never enter memory or event storage after
a match. Exact duplicate current records are treated as idempotent no-ops, preventing a partially
completed extraction job retry from creating a self-supersession chain.

Tombstone lookup is performed again inside the same storage transaction that would write the
candidate. This preserves the specified logical ordering while preventing deletion from racing a
check-then-write sequence. M4 exposes `record_tombstone()` for extraction suppression fixtures;
the user-facing deletion operation and its complete erasure/index propagation acceptance work
remain assigned to M6. Supersession deletes an old vector row when the M5-created `memories_vec`
table exists; M4 databases legitimately do not have that table yet.

The worker claims only `extract` jobs in M4. Successful memory writes enqueue `embed` jobs
atomically, but those remain queued until M5 adds embedding execution. A gracefully cancelled job
is returned to the queue without consuming an attempt, and jobs left `running` by a process crash
are re-queued at worker startup. The activity gate uses a monotonic process clock; it intentionally
resets the idle interval after restart rather than persisting transient scheduler timing.

## M3

The specification requires a noun check in the rules-only router but allows no NLP dependency.
M3 therefore uses a deterministic conservative heuristic: an alphabetic token outside a small
function-word/greeting set counts as noun-like. Retrieval remains on when uncertain. The router
emits retrieval queries now, but `/chat` does not execute them until M5 builds the required FTS,
embedding, RRF, and filtering pipeline; this planned absence is not logged as degraded retrieval.

Context budget enforcement admits whole messages and labeled items rather than truncating their
contents. Within the fixed §6.1 layout, admission follows the §6.2 preservation order; recent
turns are admitted newest-first and stop at the first turn that does not fit, so surviving
history is always a contiguous newest suffix (an older turn never bridges a gap left by a
dropped newer one). Retrieval items are admitted in supplied rank order, where skipping an
oversized higher-ranked item to admit a smaller lower-ranked one is acceptable. The configured
`current_request_reserved` is held even when the actual request is shorter. If the system policy
plus an oversized current request alone exceed the total budget, both are returned intact and the
budget is exceeded intentionally, because both are non-droppable and the request MUST NOT be
truncated.

All absolute tool paths are denied, including absolute paths that happen to point inside the
workspace, matching the M3 acceptance criterion that lists absolute paths as escape attempts.
Parent traversal and every symlink component are also denied before canonical containment is
checked. `search_files` performs case-sensitive literal line matching and accepts a relative glob;
the spec does not define regex or case-folding semantics. Tool audit events contain only tool IDs,
status/reason, and truncation state—never file contents or arguments. `search_files` traversal
relies on `pathlib` rglob not descending into symlinked directories (the default in all supported
Python versions); a test pins that behavior so a stdlib change cannot silently open a workspace
escape.

## M1

The pre-existing `src/` tree implements an older architecture, includes features beyond the
current stop lines, and contains uncommitted user work. It is retained unchanged to avoid
destroying user changes, excluded from Ruff, and not imported by the new `harness/` package.
The normative implementation follows `BUILD_SPEC.md` alongside it. No dependency deviation was
made; project metadata now contains only the allowlisted runtime and development dependencies.

The `PRAGMA journal_mode=WAL;` line shown at the top of the `BUILD_SPEC.md` §5 migration
listing is not included in `0001_init.sql`. Migrations execute inside `BEGIN IMMEDIATE`, where
SQLite cannot change the journal mode, so the statement could never take effect there — it only
appeared to work because every connection already sets WAL. WAL is established (persistently
for the database file) by `Database.connect()`, which the migration runner also uses, and the
runner now rejects pragma statements in migration files so connection settings cannot silently
drift back into schema files. The `wal` journal mode is asserted by the M1 tests.

The legacy test modules and their `conftest.py` were relocated unchanged from `tests/` to
`src/tests/`, next to the architecture they exercise. The conftest imports `src`, which requires
`llama_cpp` — not on the dependency allowlist — and, sitting at the `tests/` root, it broke
collection of the harness suite in an allowlist-only environment. The old environment masked
this by having extra packages installed. `tests/fixtures/test_cases.json` stays where the legacy
`eval/runner.py` expects it by path. The default `pytest -q` suite now collects only harness
tests and runs offline with allowlisted dependencies, as the specification requires.

Identifiers use `secrets.token_hex(4)` as `BUILD_SPEC.md` requires. Documented risk, accepted
without change: 32 bits of entropy reaches a ~50% birthday-collision probability around 77k
IDs, and turn IDs are primary keys, so a collision would abort that turn commit with an
`IntegrityError` (atomically — no partial state) rather than retry. Acceptable for a
single-user assistant at Phase 1–2 scale; revisit only if the spec revises the ID format.

## M2

No M2 route requests structured control output: the router that sets `candidate_tools` and the
tool gateway both arrive in M3, so `/chat` always uses plain chat. The §6.1 structured-output
failure contract (one retry with the same schema, then plain-chat fallback plus an
`invalid_control_output` event) is implemented in `generate_response` and its acceptance tests
drive that function directly with the fake; M3 wires it to live traffic.

The specification names no database file path. The production app uses `harness.db` in the
working directory; tests inject a temporary-directory database through the `create_app` factory.

`uvicorn harness.api.app:app` (the documented run command) is served by a lazy ASGI wrapper so
importing the module has no side effects (no config read, no database creation) — tests import
`create_app` from the same module. Consequence: binding a non-localhost host with an empty
bearer token is rejected when the first request builds the app, not at process startup; every
request then fails with a 500 (fails closed, nothing is served unauthenticated).

An unknown `session_id` returns 404 (the specification does not assign a status). The bearer
check, when the configured host is not 127.0.0.1, applies to every route including `/health`,
and compares with `hmac.compare_digest`. Empty messages are accepted and committed; the
specification does not forbid them and the CLI treats an empty line as quit.
## Phase 7 MCP ingestion is exact-tool scoped and deterministic (2026-07-22)

The operator directed conversion of the already-attached MCP document results
into Phase 7's ingestible source format. The accepted design is a deterministic
adapter registry keyed by exact canonical tool ID, preceded by an
operator-recorded per-source MCP tool allowlist. Generic `results` renaming and
model-driven receipt normalization were declined: both would silently widen a
source when a server added a tool or returned a low-quality search snippet.

Initial adapters are limited to `mcp.exa.get_contents` and
`mcp.firecrawl.scrape`, require stable public source URLs, and deterministically
fix candidate provenance to `external_document`. Search tools, Google Calendar
(which has its own verified artifact-memory path), Nous status output, unknown
tools, malformed/truncated receipts, and records without stable references
produce no item. Native structured `items` remain supported when their exact
tool is allowlisted. This adds no model call, dependency, autonomous fetch,
stop-line amendment, or Phase 8 authority; it is a narrowing Phase 7
compatibility repair under the existing durable-ingestion risk acceptance.

Live rollout narrowed the representation further. Full-content bridges also
emit MCP `structuredContent`, so gateway redaction operates on fields rather
than corrupting opaque serialized JSON. Each adapter projects at most one
12,000-character excerpt. Extraction admits at most three candidates with
bounded text, schema-enforced lowercase dotted subject keys, and one exact
contiguous source span. These bounds match the resident model's 120-second
budget and the pre-existing containment contract; no containment check was
relaxed.

The operator subsequently ratified search and listed-Calendar results. Exact
adapters are extended to `mcp.exa.search`, `mcp.firecrawl.search`, and
`mcp.gcal.list_events`. Search rows require public URLs and are treated as
document metadata, not fetched page truth; listed events require
bridge-validated stable event IDs and use `external_calendar`. `get_event`,
`create_event`, and `update_event` are not added: their existing verified
artifact-memory path remains authoritative. Expanding an existing source now
updates its exact tool scope and stated purpose atomically with an audit event.

## Phase 8 ratified early by operator waiver of its entry gate (2026-07-24)

Peter directed Phase 8 (memory lifecycle) implementation to begin immediately,
bypassing the unmet entry gate. Executed as the M17 pattern: this entry is the
recorded governance change; `BUILD_SPEC_PHASE8_DRAFT.md` is renamed to
`docs/specs/BUILD_SPEC_PHASE8.md` and becomes normative for memory-lifecycle
scope only; `CLAUDE.md` carries the authority-order and workflow amendments.
This is an owner-authority adoption, not a stop-line amendment: Phase 8 amends
zero stop lines (§0.2) and every prior stop-line bullet remains in force
verbatim.

Gate disposition, against the 2026-07-22 evidence memo
(`build_history/phase8/planning/PHASE8_ENTRY_EVIDENCE.md`):

- **Item 1 (suite, posture reports, risk review):** the full offline suite and
  repository-wide lint were re-run green at this ratification. The Phase 2–7
  posture reports are historical PASS records, not freshly regenerated —
  Phase 7's predates live ingestion — and are waived as fresh entry
  measurements; regeneration is owed at the next version-update ceremony. The
  `RISKS.md` review and Phase 4 §7 ledger check were performed at this gate
  with no status changes and no triggered ledger item.
- **Item 2 (≥28 days ingest tenure, ≥100 external memories):** unmet in fact —
  roughly 2 days of tenure and 15 rows at the memo. **Waived.**
- **Item 3 (operator-qualified real contradiction):** the rescheduled-Calendar
  slot pairs (`mem_c8c8f850`/`mem_9e6f9e27`, `mem_4581ba40`/`mem_4b015f91`)
  are accepted as the real contradiction per the memo's recommendation.
- **Item 4 (re-ratification against evidence):** performed against partial
  evidence. Every numeric placeholder — 28-day duration, 100-memory minimum,
  30-day volatile and 180-day seasonal horizons, 90-day staleness half-life,
  20-item digest cap — is adopted **provisionally** as the shipped default,
  not confirmed.

Compensating bounds, binding:

- Phase 8 lands dormant: `[lifecycle].enabled = false`, and no shipped row
  carries a non-default validity or partition value (spec ground rule,
  unchanged).
- Before `[lifecycle].enabled` is ever set `true`, the waived evidence must be
  re-measured and every provisional threshold confirmed or replaced against
  the then-real corpus, recorded here. Flipping the switch without that
  recheck violates this decision.
- A new `RISKS.md` row records the built-ahead-of-evidence residual with that
  revisit condition; the three spec-named Phase 8 rows (wrong-expiry utility
  loss, partition misassignment, digest fatigue) land alongside it.

Version posture: ratification plus dormant landing is patch/minor-tier
accumulation on a branch; no stop line changes, so nothing here is MAJOR. The
MINOR bump lands at the phase's posture gate (M33), and enabling
`[lifecycle]` later is its own MINOR boundary gated on the re-validation
above.
## M31 implementation deviations from BUILD_SPEC_PHASE8 §5 (2026-07-24)

Four narrow deviations, none touching a stop line:

1. **Horizon column name.** §5 wrote `valid_until TEXT`, but the real schema's
   `valid_until` already carries the supersession contract's closure timestamp
   (and `expires_at` carries retention expiry). Under §5's "names final at
   build time against the real schema" clause the lifecycle horizon landed as
   `lifecycle_valid_until`. Reusing `valid_until` would have made every
   "current row" predicate ambiguous between closure and horizon.
2. **One extra event type.** `memory_lifecycle_restored` audits the operator's
   reversal (`stale/archived → active`) distinctly from `memory_marked_stale`;
   the §5 list had no event for the §5.1-required reversibility.
3. **Unconditional status exclusion.** Non-active rows are excluded from
   injection, core eligibility, and default listing regardless of
   `[lifecycle].enabled`, because rows can only leave `active` via the
   enabled-gated sweep or an explicit operator action — the filter is provably
   inert while disabled (golden tests), and an operator's archive decision
   keeps holding if the switch is later flipped off. §4's "ranking unchanged"
   binds the M32 recency factor, which stays strictly switch-gated.
4. **Contradiction tables in 0009.** §5 is one migration, so the digest tables
   land now with zero writers; all digest machinery remains M32.

## Policy-denied actions replan instead of striking tasks dead (2026-07-24)

Diagnosis of the operator's recurring "budget exhausted" failures: of the nine
exhaustions in the live store since 2026-07-18, eight were
`max_consecutive_failures`, not size limits. The only failure mode still live
after the 2026-07-21 gcal `event_id` repair and the `step_not_active` drain fix
was web research: the planner assigns `web_fetch` to content-fetch steps, but
`web_fetch` reaches only the two egress-allowlisted infrastructure hosts, so
every fetch of a search-result URL dies `host_not_allowed`; the tool that can
fetch arbitrary pages (`mcp.firecrawl.scrape`) was absent from the step's tool
list, so reaching for it died `tool_not_allowed`. Three deterministic denials
killed the task (task_b71038ff).

Operator decision (Peter, 2026-07-24): fix the fetch-step tool selection and
make policy denials trigger plan revision rather than accumulate as fatal
strikes. Four changes, none touching a stop line — external actions remain
deny-by-default, every denial is still enforced and recorded as
`action_denied`, and only the failure-budget accounting around a denial moves:

1. `web_fetch`'s registered description now names its exact allowlisted hosts
   and states it never works for arbitrary pages, so the planner can see the
   constraint it previously had to guess.
2. Committed plan steps that include `web_fetch` are deterministically
   augmented with the ratified content-fetch fallback (`mcp.firecrawl.scrape`,
   `plan.augment_fetch_steps`) when that tool is registered and offered to the
   plan; the mid-step model always has a legal move for arbitrary pages.
3. A `tool_not_allowed` or `host_not_allowed` denial that lands at two or more
   consecutive failures triggers a plan revision (bounded as ever by
   `max_plan_revisions`) with the denial named in the planner instruction.
   The first such strike is left alone so the model can self-correct inside
   the step; once the revision budget is exhausted, denials revert to
   ordinary strikes and the failure budget remains the backstop.
4. Committing a plan revision resets `consecutive_failures` to zero: a fresh
   bounded plan is a fresh start (this also covers the pre-existing
   repeated-refusal and repeated-action revision paths). Total `failures`
   still accumulates for audit.

Acceptance tests: `tests/m9/test_policy_denial_revision.py`. The scheduled
budget snapshot is unchanged; no schema, API, or transaction contract moved,
so this is patch-tier.

## M32 deviations — ranking and digests (2026-07-24)

Three narrow deviations, none touching a stop line:

1. **Migration 0010 rather than an edit to 0009.** The digest tables shipped
   dormant in 0009 (M31 deviation 4); the optional `suggested_resolution`
   column therefore lands as its own migration, since 0009 may already be
   applied to the production database.
2. **Suggestions ship with no producer.** §6.3 permits ("MAY") a
   model-suggested resolution. The column, its CHECK constraint, its inert
   semantics, and its operator-surface display all ship, but no code path
   writes one in v1 — adding a producer would mean a fourth resident-model
   call beyond the three §0.3 enumerates exhaustively, which that section
   forbids without a spec amendment. The storage exists so the operator
   surface's contract is settled before any future producer is proposed.
3. **One open digest, not a per-pass batch.** Confirmed pairs accumulate into
   a single open digest until it reaches `digest_max_items` or is fully
   resolved. This makes the cap a real bound on operator review load (§6.3's
   digest-fatigue concern) rather than a per-pass bound that could open
   unbounded digests.

## M33 deviations — partitions, scenarios, posture (2026-07-24)

Four narrow deviations, none touching a stop line:

1. **One event type beyond §5's list.** `session_partition_set` audits a
   session's partition-context change distinctly from `memory_partition_set`,
   which audits a memory's reassignment. Both payloads carry ids and labels
   only.
2. **Partition is not part of supersession matching.** The supersession
   contract is inviolable and matches on `subject_key` alone, so a
   same-subject write from another partition still closes the earlier row.
   Rather than amend a contract this phase has no mandate to touch, the
   Phase 8 gate counts cross-partition supersessions as a leak metric that
   fails the gate, and the residual is recorded on the partition-misassignment
   RISKS row.
3. **Partition filters are unconditional, not switch-gated.** Following M31
   deviation 3: a row or session leaves the default partition only through an
   explicit operator action or the enabled-gated control call, so the filters
   are provably inert while dormant (golden tests), and an operator's
   partition decision keeps holding if the switch is later turned off. What
   §4 gates on the switch — the M32 recency factor, digest detection, and
   per-partition consolidation — remains strictly gated.
4. **External memories take the default partition.** Phase 7 ingestion
   sources carry no partition of their own in v1, so external rows land at
   `partition_default`; promoting an external memory to a human fact
   preserves its partition rather than resetting it. Giving sources their own
   partition would be a Phase 7 surface change, which this phase does not
   have a mandate to make.

## Phase 9–12 specs ratified out of drafts; every entry gate remains closed (2026-07-24)

Peter directed that the four forward-planning drafts of 2026-07-19 be promoted
to full build specs. Executed as the M17 pattern: this entry is the recorded
governance change; `docs/specs/drafts/BUILD_SPEC_PHASE{9,10,11,12}_DRAFT.md`
are renamed to `docs/specs/BUILD_SPEC_PHASE9.md`–`BUILD_SPEC_PHASE12.md` and
become normative for standing-grant, long-horizon-goal,
assistant-originated-communication, and reflective-governance scope
respectively; `CLAUDE.md` carries the authority-order, workflow, and hard-rule
amendments. `BUILD_SPEC_MOBILE.md` stays in `drafts/`, unratified.

This differs from the Phase 8 waiver of the same date in kind, not just
degree: it confers **document authority only**.

- **No entry gate is waived.** Each spec's §0 gate is unmet and binding: no
  Phase 9–12 code may be written until its items pass or a future recorded
  operator decision waives them. Phase 10's gate additionally requires
  Phase 9 built, green, and production-proven; building ahead of any of these
  gates is a stop-line violation by each spec's own terms.
- **Entry-time re-ratification is still owed.** The governance milestones
  (M34/M38/M42/M46) were NOT discharged today; each still requires its
  evidence memo, its `RISKS.md` rows, and operator re-ratification of the
  spec against real evidence, and remains the act that confirms or replaces
  every numeric threshold. Until then all thresholds are provisional
  placeholders, and per-phase `build_history/` records land at those
  milestones, not now.
- **No stop-line amendment becomes operative.** Phase 9 ratifies two
  amendments as text (Phase 4 §6.5 confirmation-always; Phase 6 park-for-
  human), Phase 10 one (goal origination), Phase 11 one (push content),
  Phase 12 zero by design. Each is inert until its phase is built and its
  machinery operator-ratified per its own spec — until a grant row, a goal
  row, or a ratified message class exists through those built surfaces, every
  pre-amendment stop line binds behavior verbatim. Nothing that runs today
  changes behavior in any way.

Version posture: a documentation-only ratification is patch-tier
accumulation on a branch. The MAJOR-tier question raised by the Phase 9 and
11 amendments (external-action posture) attaches to the release that makes
them operative — Phase 9's build and posture gate at the earliest — not to
this ratification.

## Phase 9 entered by operator direction; M35 authorized, M36–M37 stay gated (2026-07-25)

Peter directed Phase 9 implementation to begin, one day after
`BUILD_SPEC_PHASE9.md` was ratified with its §0 entry gate explicitly closed
and not waived. Executed as the M17 pattern: this entry is the recorded
governance change. The gate was **measured before disposition**
(`build_history/phase9/planning/PHASE9_ENTRY_EVIDENCE.md`), and the
measurement splits the phase.

Gate disposition:

- **Item 1 (suite, posture, risk review):** suite and lint green at this
  ceremony; PHASE2–8 posture reports accepted as historical PASS with
  regeneration owed at the next version-update ceremony, unchanged from the
  Phase 8 disposition. Full `RISKS.md` review performed.
- **Item 2 (≥30 clean unattended scheduled fires):** **0** — zero schedules,
  zero task templates, zero fire events, all 74 production tasks
  `origin=api`. Phase 6 has never fired unattended on this deployment. **Not
  waived; blocks M36.**
- **Item 3 (≥50 confirmed executions across ≥2 tools, correction rate
  recorded):** 59 confirmed across 13 distinct tools — count satisfied. The
  correction rate is unmeasurable: no corrections table, no undo/edit/flag
  signal, no event recording an operator correcting a completed action. §0
  item 3 prescribes this case — "if corrections were never tracked, M35
  builds the tracking and the gate for M36 re-arms on 14 more days of data" —
  so **M35 is authorized by the spec's own text, not by a waiver.**
- **Item 4:** performed against the measured memo.

**M35 proceeds. M36 and M37 do not.** M35 follows the spec and changes no
behavior by its own acceptance criteria (gateway golden comparison, switch on
and off). M36 would require waiving an explicit, non-placeholder,
calendar-based re-arm clause *and* a gate item at literal zero, and the
measurement shows it would return nothing for that cost: the best
(tool, argument-shape) pair in the entire production history has **2 clean
executions over 0.1 days** against the §4 threshold of 30 over 14 days,
because real arguments are near-unique per call (`mcp.gcal.create_event`: 7
executions, 7 distinct shapes). A grant surface built today could not issue a
single grant. Deferring costs no capability.

**Design question recorded, deliberately unresolved:** exact-shape grants
(§6.1, no wildcards) may be structurally mismatched to this operator's tool
mix. The options — lower `eligibility_min_clean` against measured reality,
amend §6.1 to bind a parameter subset with the remainder range-bounded, or
accept that the first eligible pairs are low-variance `mcp.nous-status.*`
tools rather than the calendar tools that motivated the phase — belong to
M36's re-armed gate, resolved before M36 is written rather than during it.
Re-arm dates: corrections data no earlier than **2026-08-08** (14 days from
M35 landing); item 2 cannot re-arm until scheduled origination is enabled in
production and accumulates 30 clean fires.

Compensating bounds, binding: Phase 9 lands dormant (`[grants].enabled =
false`), M35 ships zero grant rows and no gateway change, and the two §0.2
stop-line amendments stay inoperative text — external mutations keep
`confirmation_policy: "always"` and scheduled confirmation-gated actions keep
parking, exactly as before this entry.

Version posture: M35 is patch-tier (evidence capture, no external behavior
change). The MINOR boundary is Phase 9's posture gate at M37; the MAJOR
question raised by the §0.2 amendments attaches to M36, when they first
become operative.

## Scheduled origination enabled in production to generate the Phase 9 gate evidence (2026-07-25)

Peter directed that the Phase 9 gate clocks be started. `[schedules].enabled`
is now `true` in the deployed `config.toml` — the **first production
activation of autonomous task origination** on this deployment, three days
short of a year after Phase 6 was built and posture-verified offline. The M34
disposition measured that gate item 2 stood at 0 of 30 unattended fires
precisely because this switch had never been flipped.

What this does and does not change:

- **No new action authority.** Phase 6 v1 semantics are untouched: a scheduled
  task that reaches a confirmation-gated action still parks for a human, and
  the Phase 9 §0.2 amendments remain inoperative text (M36 is gated). The
  operative effect is that tasks can now originate from a ratified schedule as
  well as from a typed request.
- **Bounds in force:** `max_fires_per_day = 12`, overlap policy `skip`,
  exactly-once firing under crash injection, bounded catch-up. The ratified
  `status-check` template (`template_f97d166f`) additionally caps itself at 8
  steps, 6 tool calls, and 2 plan revisions, and its goal names the three
  `mcp.nous-status.*` tools explicitly and forbids web search and URL fetches
  — a deliberate guard against the 2026-07-24 fetch-step tool-selection
  defect, since this template runs unattended.
- **Why this template.** The `mcp.nous-status.*` tools take zero arguments
  (`{}`), so they are the only tools in the corpus whose argument shape is
  stable enough to accumulate ledger evidence at all (M34 finding). One fire
  exercises three such pairs, so a twice-daily schedule closes both clocks
  together: 30 fires and 30 clean executions per pair at day 15, with the
  ledger's ≥14-day span requirement binding at the same point.

M35 was deployed in the same change (image rebuilt, migration 0012 applied in
production, `corrections`/`standing_grants` present, grants surface live), so
corrections can be recorded against the executions this schedule produces.

**Pending operator action.** The schedule row itself is not yet registered —
the command was refused by the agent harness's permission classifier, which
is the correct place for a human to stand. Until an operator runs
`schedule-add`, `schedules` holds zero rows and nothing fires; the enabled
switch and the ratified template are inert without it. Both clocks start at
that command, not at this entry.

Version posture: enabling a previously dormant feature is a MINOR boundary by
the `CLAUDE.md` versioning rule. The bump is deferred until the schedule is
actually registered and a first fire is observed clean, so the release
boundary marks working behavior rather than an armed switch.

## Phase 9 gate item 2 clock started: status-check registered twice daily (2026-07-25)

The pending operator action of the entry above is discharged. `schedule_795450bf`
registers `template_f97d166f` (`status-check`) at cron `0 9,21 * * *`, enabled,
overlap policy `skip`, first fire `2026-07-25T09:00:00Z`. Gate item 2's
numerator begins accumulating at that fire, not at this entry.

Cadence, chosen by Peter on recommendation: twice daily, not daily and not
faster. Daily would put 30 fires at 2026-08-24, two weeks behind the
corrections re-arm; twice daily closes both clocks together around 2026-08-09,
with the ledger's ≥14-day span requirement binding at the same point. Faster
was declined on principle rather than on capacity — `max_fires_per_day = 12`
would permit hourly and reach 30 fires in under two days, but `BUILD_SPEC_PHASE9.md`
§0 item 2 names the design v7 §9.3 gate a **calendar-time** gate, and a count
harvested in 48 hours would satisfy its arithmetic while proving nothing about
unattended operation over time. The gate is meant to buy operational
experience; compressing it buys the number and not the experience.

Operational note for anyone repeating this: `schedule-add` resolves its first
positional argument as a `template_id` only, so the template *name* returns
404 "template not found". `get_template` accepts either, `create_schedule`
does not. Nothing was changed to accommodate this; it is recorded so the 404
is not misread as a missing route.

## Grant-shape mismatch resolved: the constraint is §6.2 evidence grouping, not §6.1 matching (2026-07-25)

Resolves the `RISKS.md` grant-shape mismatch row and the design question the
M34 evidence memo deliberately left open. `CLAUDE.md` and that memo both
require this resolved before M36 is written; this entry is that resolution.

**Correction of record.** The M34 memo, this file's 2026-07-25 entry, and the
`RISKS.md` row all frame the fix as amending §6.1 to permit "a parameter subset
with the remainder bounded by range or enum," described as "a real widening of
blast radius." That framing is wrong on the facts of the built code. §6.1
already permits each parameter to be an exact value, a closed enum, or a
bounded numeric/date range, and `harness/grants/shapes.py` implements all three
(`matches()` is exact and total over whichever constraint kind each parameter
carries). Grants were never restricted to exact argument values.

The exact-shape problem is one section over, in the ledger. `evidence()` builds
its grouping key as `shapes.exact_shape(json.loads(row["arguments"]))`
(`harness/grants/ledger.py:76-77`), so **evidence** is accumulated per exact
argument identity even though **grants** may be enum- and range-shaped. That
asymmetry, not §6.1, is why `mcp.gcal.create_event` shows 7 executions across 7
shapes: every per-call date and title starts a new pair at zero. The measured
numbers in the memo stand; only their attributed cause changes.

**Disposition, in force:**

1. **Accept status-tool-first eligibility now** (memo option 3). Already in
   motion — the registered schedule exercises three zero-argument
   `mcp.nous-status.*` pairs per fire. It needs no amendment and yields a
   genuine end-to-end proof of the standing path. It is a first move and not a
   destination: what it earns is unattended disk-usage reporting, and it never
   generalizes, because the property making those tools eligible is that they
   take no arguments.
2. **Adopt the §6.2 evidence change as the design work owed before M36**
   (memo option 2, correctly located). The ledger should count a pair's
   evidence as the executions that would have matched a declared candidate
   envelope, via the existing `shapes.matches()`, rather than those with
   byte-identical arguments. Dispatch-time matching is untouched: §6.1 stays
   exact and total, the confirmation path stays as-is, and no stop line moves.
   What changes is that the ledger can report "24 confirmed executions inside
   this envelope over 21 days," which describes real operational experience
   more honestly than exact-identity counting, which systematically undercounts
   it. Not implemented in this entry — recorded as the resolved direction, to
   be built at the M36 gate ceremony against real corrections and fire data.
3. **Lowering `eligibility_min_clean` is declined as a standalone remedy**
   (memo option 1). The binding constraint is shape uniqueness, not the count:
   with 7 gcal executions in 7 distinct shapes, no threshold above 1 unlocks a
   calendar grant. It would only accelerate the zero-argument status tools —
   which item 1 already delivers — while uniformly lowering the evidence bar
   for every tool, including high-blast-radius ones. Any future threshold
   change is to be calibrated against per-envelope numbers produced by item 2,
   not adopted ahead of them.

**Residual risk, unchanged in substance.** Post-hoc envelope drafting replaces
exact-shape starvation as the live failure mode: an operator could draw a wide
envelope after the fact to sweep up enough history to manufacture eligibility.
This is the "grant-shape drafting error" row M34 already required. Binding
mitigation for item 2's implementation: the envelope MUST be declared before it
is scored, and the declared envelope is what `evidence_snapshot` stores. An
envelope inferred, widened, or fitted to history by the implementation — rather
than declared by the operator and then scored — is a stop-line violation of
§9's no-open-ended-shapes rule exactly as a wildcard would be.

Phase 9 posture is otherwise unchanged by this entry: `[grants].enabled =
false`, zero grant rows, M36–M37 gated, both §0.2 amendments inoperative text.

## Correction: gated tools cannot fire unattended, so the two Phase 9 clocks are decoupled (2026-07-25)

Discovered before the first fire and corrected the same day. The
`status-check` schedule registered earlier today could never have produced a
single clean unattended fire, and the two entries above state a premise that
is false on the built code.

**The finding.** All three `mcp.nous-status.*` tools are confirmation-gated:
their `mcp_tool_policies` rows carry `confirmation_policy = NULL`, so
`harness/mcp/manager.py:237` falls through to the `"always"` default, and every
historical `nous-status` action in production shows `requires_confirmation = 1`
with an operator's `confirmed_at`. In an unattended run `harness/agent/loop.py:606`
executes only when `not action.requires_confirmation`; otherwise the task sits
in `waiting_for_user` — Phase 6 v1's park — and expires at
`default_task_deadline_s = 3600`. The `status-check` fire would have planned,
proposed `disk_usage`, parked, and expired, twice a day, indefinitely.

**What was wrong in the record.** The 2026-07-25 enablement entry claims "one
fire exercises three such pairs, so a twice-daily schedule closes both clocks
together: 30 fires and 30 clean executions per pair at day 15," and the
gate-clock entry above repeats it. Both are withdrawn. The template was
designed on an assumption about those tools' confirmation posture that was
never checked against `mcp_tool_policies` or the `actions` history.

**The structural point, which outlives the fix.** The two clocks are mutually
exclusive on any one tool. `harness/grants/ledger.py` counts only actions with
`requires_confirmation = 1 AND confirmed_at IS NOT NULL AND status = 'completed'`.
So a gated tool parks unattended and yields no clean fire, while an ungated
tool completes unattended and yields no ledger evidence by construction. No
configuration produces both from the same tool, because unattended execution of
a gated tool *is* what a standing grant would authorize — which is M36, gated.
It follows that item 2's 30 fires were always going to be local-tool fires:
under Phase 6 v1 every external tool is gated (`harness/tools/external.py:149`
is `"always"`; MCP defaults to `"always"`), so no schedule can make an
unattended external call at all. This is not a weakening of the gate; it is the
only thing Phase 6 v1 permits, and it is what design v7 §9.3 actually
enumerates — exactly-once firing, bounded catch-up, caps, overlap-skip, audit.

**Disposition.** `schedule_795450bf` removed. Replaced by `schedule_22d4668e`
firing the new `heartbeat` template (`template_13902146`) at the same
`0 9,21 * * *`, capped at 4 steps / 2 tool calls / 1 plan revision, whose goal
calls `get_current_time` once and forbids every other tool, web search, URL
fetch, and all file access. `get_current_time` takes the `ToolSpec` defaults —
`side_effect_level = "none"`, `confirmation_policy = "not_required"` — so the
fire completes unattended and touches nothing external. It is a heartbeat, not
a health check, and is named accordingly: what it proves is that scheduled
origination behaves when nobody is watching, which is exactly what item 2
measures. The workspace-path tools were rejected for this template because
`~/harness-workspace` resolves to `/data/harness-workspace`, which does not
exist in the container — those fires would fail rather than complete, muddying
the very count they exist to produce. The `status-check` template is retained
unscheduled for post-M36 use.

**Declined: ungating the `nous-status` tools** by setting
`confirmation_policy = "not_required"` on their MCP policy rows. It would have
made the original template work, and the blast radius of three zero-argument
reads is genuinely small. It is declined because that lever grants strictly
broader authority than the standing grant it would be standing in for —
permanent, in every context, with no budget, no shape binding, and no
forfeiture — through the Phase 5 policy surface, in the same fortnight we are
measuring whether the Phase 9 grant machinery is needed at all. Bypassing the
machinery to make its own gate pass is the wrong precedent regardless of blast
radius.

**Consequence for the ledger clock.** It is no longer served by the schedule at
all. Ledger evidence accrues only from ordinary interactive confirmed use,
which is where the 59-execution corpus came from and where the near-unique
argument shapes live — so the §6.2 declared-envelope change recorded above is
now the whole of the plan for making that evidence countable, not a refinement
of it. The 2026-08-08 corrections re-arm date is unaffected: it depends on
elapsed days since M35, not on fires.

## Heartbeat template raised to 6 steps after an off-clock measurement; schedule swapped (2026-07-25)

The `heartbeat` template registered earlier today would have failed every fire
on its step budget, for a reason independent of the planner defect that killed
the 09:00Z fire. Measured before the 21:00Z fire rather than discovered by it.

**The measurement.** `task_af4d4db8` (09:00Z, the only fire so far) died at
`plan rejected: P2_EVIDENCE_REQUIRED` with `max_plan_revisions = 1` — one
rejection, no revision left. The repair-prompt fix for that rejection is in
`harness/agent/plan.py:190-206` and is live in the running image, so the goal
was re-run off-clock as an ordinary `origin=api` task (`task_fb8541a3`) to see
what it costs when the planner succeeds. It completed — result "The current UTC
time is 2026-07-25T18:14:55.779722Z on Saturday.", 0 revisions, 1 tool call —
and spent **5 steps** against the template's `max_steps = 4`.

**Why five.** The planner splits the goal's two clauses into two plan steps
(`step_12aac655` calls the tool, `step_b0eb6354` states the result). The cycles
are: dispatch `get_current_time`; complete step 1; a `decision_refused` cycle
(`asserted_criteria_require_complete_step`) where the model tries to finish
before step 2 is complete; complete step 2; finish. Enforcement is
`spent.steps >= max_steps` at `harness/agent/loop.py:113`, so a 4-step budget
kills the task on the fifth cycle, before the finish decision. The 09:00Z fire
never reached this because it died in planning.

**Disposition.** `template_21d339f8` (`heartbeat-v2`) replaces
`template_13902146`, same goal text, budgets `max_steps = 6`,
`max_plan_revisions = 2`, `max_tool_calls = 2` (only 1 was used). Six leaves one
refusal cycle of margin; two revisions leave one planner slip of margin.
`schedule_22d4668e` removed, `schedule_206e5ea8` registered on the v2 template
at the same `0 9,21 * * *`, enabled, overlap `skip`, next fire
`2026-07-25T21:00:00Z`. Templates have no edit-in-place, so this is add-and-swap
rather than an edit; `template_13902146` is soft-disabled and `status-check`
stays retained-unscheduled as recorded above.

**What was not done, and why.** The goal was not collapsed to a single clause to
fit the 4-step budget. That would tune the goal to the budget rather than the
reverse, and the second step — stating the result — is the part that proves the
fire produced an answer rather than merely dispatched a tool. Nothing about the
template's authority changed: the tool allowlist, the prohibitions on web
search, URL fetch, and file access, and `get_current_time`'s
`side_effect_level = "none"` / `confirmation_policy = "not_required"` posture are
all untouched. Raising a step cap changes how long an unattended task may think,
never what it may touch.

**Caveat on the method, recorded so the number is not over-read.** `POST /task`
applies the global `[agent]` budgets (`max_steps = 20`, `max_plan_revisions = 3`),
not template overrides — which is exactly why the off-clock run completed and
the step count was observable at all. It establishes that the goal costs 5 steps
under this model; it does not exercise the v2 caps. The 21:00Z fire is the first
test of those.

**Gate item 2 stands at 0 of 30 clean fires.** The numerator begins at the first
fire that completes, not at this entry.
