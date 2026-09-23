# Progress

## Four operator-approved repairs: reporting, gating, and redaction (2026-09-23)

`tasks.partial_result` now counts an auto-accepted external call
(`external_calls` row, no confirmation) as a performed effect alongside a
confirmed one, fixing `task_c8354b1a`'s false `performed_effects []` after it
created Vikunja reminder 31. `_goal_authorizes_write_file` tokenizes its
verb/noun match on letters alone (`_ALPHA_WORD`, shared with the reminder
gate), fixing the same trailing-punctuation fault already repaired for
`create_reminder` — "Write a file." now offers `write_file`. `plan_proposed`
and `revise_plan_requested` now redact model prose before `record_event`,
since both carry raw model output the secret detector otherwise never sees.
All three proven red-then-green; see DECISIONS.md for each. Separately,
`test_policy.py` and `test_agent_resumption.py` had outrun their
`tests/unit/CLAUDE.md` and `tests/integration/CLAUDE.md` budget lines; both
lines are raised with a one-line reason and the stale "over budget" framing
removed from each module's docstring. Full offline suite green
(`uv run pytest -q`, `ruff check`, `ruff format --check`) on every commit.

## `_rewrite_envelope` stops re-rooting an envelope's own output-level siblings (2026-09-23)

`task_c8354b1a` (15:18Z) proposed `latest.output.status_code` on a
`create_reminder`-only step; `_rewrite_envelope` re-rooted it to
`latest.output.body.status_code`, a field HTTP's envelope never produces
(`status_code` sits beside `body`, `gateway.py:624`, not inside it), and every
revision re-corrupted the same criterion until the task exhausted its
revision budget. Checked MCP's envelope construction the same way
(`gateway.py:549`) and found two more siblings of `mcp_result`:
`omitted_content` and `_mcp_tool_error`. A new `_ENVELOPE_SIBLINGS` constant
names both markers' siblings next to `_ENVELOPE_MARKERS`, cited to the
construction sites, and `_rewrite_envelope` now leaves a path naming one of
them unchanged instead of nesting it under the marker. Everything else from
`10510c6` is unchanged, including that a path already written under the
marker is left as written. Proven red-then-green with a table case per
sibling and an end-to-end `plan.produce()` case on a real `create_reminder`
step. Full offline suite green. See DECISIONS.md for detail.

## `create_reminder` gate narrowed; F1 envelope repair; F2 audit events for `revise_plan` and raw plan proposals (2026-09-23)

`task_26e381a3` used the 2026-09-22 widened gate to call `create_reminder` on
a goal that only asked about reminders, and the tool auto-accepted (it is
`receipt_class="verifiable"`, not `fire_and_forget` — only `fire_and_forget`
sends require confirmation, `dispatch.py:242-247`), creating a real Vikunja
reminder that the operator deleted. `allowed_tool_ids`'s reminder gate is
narrowed again: `"remind"` alone still clears it, but the bare noun
(`reminder`/`reminders`) now needs an accompanying verb that asks for a new
one, so a goal that only reads or removes reminders is not offered a tool
that writes one. The same task's plan held a v1 evidence path,
`latest.output.body.reconciliation.body.remind_at`, that `_rewrite_envelope`
had re-rooted onto `body` a second time — `reconciliation` was already a
top-level receipt field (2026-08-09) and was never under `output` in any
envelope; the repair now checks for a bare receipt field before treating
anything as envelope-relative. Both proven red-then-green. Separately, added
two audit-only events with no read path anywhere (prompt assembly, recovery,
or a type-filtered query): `revise_plan_requested` (the target step, the
model's decision verbatim, and `active_step_ready`) and `plan_proposed` (the
raw structured-output plan document, written before any normalization), so
why the model revises an already-complete step can be diagnosed from the
record instead of guessed at. Corrected the 2026-09-22 DECISIONS.md entry's
mistaken claim that `create_reminder` still parks at confirmation. Full
offline suite green. See DECISIONS.md for detail.

## `create_reminder` gate widened and its tokenizer fixed; `P3_UNBACKED_EFFECT_CLAIM` built and removed (2026-09-22)

`allowed_tool_ids`'s reminder gate no longer requires a verb alongside the
noun, since `task_516bf1ca`, `task_1ec6a237`, and `task_6f2ed8eb` had all
expired after "Remind me ..." goals with no verb were denied
`create_reminder` and the planner substituted a tool that could not do the
job. Review then found the gate still failed on trailing punctuation ("Set a
reminder.") because it shared `_GOAL_WORD`, which keeps `.` for path
fragments; the reminder check now tokenizes on letters alone. Both proven
red-then-green; the gate test moved from `tests/security/
test_capability_escalation.py` to `tests/unit/test_policy.py` (pure
text-offer policy, no adversarial channel). Separately, a new plan rule
(`unbacked_effect_claims`, `P3_UNBACKED_EFFECT_CLAIM`) was built against the
same measurement's fabrication finding and then removed on operator decision
after review: it would have rejected an honest terminal report
(`_compact_terminal_assertions`, `plan.py:277-318`) with the same word match
that caught the fabrication — a word match cannot distinguish the two. The
fabrication gap stays open, unobserved in production, pending a repair that
can tell a backed report from an invented one. Full offline suite green. See
DECISIONS.md for detail.

## vllm-gen reverted to Qwen3.8-27B-W4A16-AutoRound + DFlash2, thinking off (2026-09-22)

`vllm-gen` had drifted through two undocumented config swaps (2026-09-21,
2026-09-22 morning) to thinking-on variants that left `reasoning_headroom_tokens
= 0` mismatched with the server, causing two chat-started tasks to fail
planning on `P0_OUTPUT_TRUNCATED`. A 78-call blinded measurement (13 goals ×
thinking off/on/medium × 2 reps) found no meaningful quality gap once
tool-registry gaps are excluded, and surfaced an independent `validate_plan`
gap (accepts a plan step asserting an effect with no matching tool) that is
not fixed by this change. Operator decided thinking off; `start_vllm_nous.sh`
restored byte-identical from `start_vllm_nous.sh.bak-2026-09-21`, unit
`Description=` updated to match. Full incident, measurements, and live
verification: `build_history/operations/VLLM_REVERT_AUTOROUND_DFLASH2_2026-09-22.md`.

## Three context-size optimizations for chat and agent turns (2026-08-31)

Implemented and deployed live together (commit `1859c40`), per operator
direction ("Do all three"; see DECISIONS.md). `agent/nodes/decision.py` now
scopes the decision-call capability catalog to the tool IDs named in the
active plan's steps, passing `scope=plan_tools` to `capability_catalog` and
`unlisted_capability_ids` to `assemble_agent_context` so out-of-scope tools
still render in a names-only compact listing rather than dropping out
entirely; an empty `plan_tools` set falls back to the full catalog.
`router/rules.py`'s `CHAT_TOOLS` shrank from 9 to 7 entries by removing
`grep_files` and `file_info`, each of which had one lifetime call and cost
393 tok/turn; both remain reachable via task dispatch. `chat/turn.py` no
longer appends `OWN_TASKS_CLAUSE` to the system message — it now passes
`task_guidance=OWN_TASKS_CLAUSE` to `assemble()`, which renders it as a
per-turn `[TASK GUIDANCE trust=system]` context block instead, so the first
`start_task` of a session no longer invalidates the prefix cache.

Measured: scoped catalog ~270 tok versus 3668 tok full catalog for a typical
3-tool step. Post-deploy latency: simple chat warm 0.73-0.80s (was 1.5s,
~50% improvement), simple chat cold 2.23s, with retrieval ~3.1s (was 3.4s).

## External tool actions auto-accept (2026-08-27)

Implemented the operator-directed amendment recorded in DECISIONS.md:
external tool calls other than `fire_and_forget` no longer park a task on
`waiting_for_user` for a confirmation prompt. `prepare_dispatch` now sets
`requires_confirmation` from `spec.receipt_class == "fire_and_forget"`
rather than `spec.confirmation_policy == "always"`; the gateway's admission
check and `verify_action` both moved from re-deriving authorization off
`spec.confirmation_policy` to reading the durable action row
(`action.requires_confirmation and action.confirmed_at is None`), which was
already the transaction-committed answer. `ToolGateway._grant_backed`,
now unreferenced, was deleted. `tests/integration/test_reconciliation_flow.py`
gained a `gated` parameter on its `_confirmed_action` helper and a test
proving an auto-accepted action is still verified against provider evidence
(`reconciliation_started` event, receipt with reconciliation body);
`tests/security/test_grant_abuse.py` asserts the in-flight grant's authority
via the action row instead of the deleted method. Full suite green.

## Refactoring pass: app decomposition, test reorganization, 15-dimension eval suite (2026-08-23)

Three-part refactoring pass across the harness. **Part A** decomposed eight
oversized files along natural seams: `agent/graph.py`'s nodes into a `nodes`
package, `store/tasks.py` into a `task_rows.py` primitives module plus a
re-export facade (turning the `tasks`↔`actions`↔`plans` import cycle into a
DAG), plan rules out of `agent/plan.py`, `tools/gateway.py` split with
`resolve_workspace_path` moved to `tools/paths.py` (the single confinement
site named by BUILD_SPEC_PHASE13 §6.2 is unchanged, only its address is),
the chat-turn pipeline moved out of `api/routers/chat.py` into a new
`harness/chat/` package with `TurnDeps` mirroring `IterationDeps`, the
builtin tools split, the operator CLI split, and console output extracted —
roughly 5000 lines of oversized files decomposed with no behavior change.
**Part T** relocated `test_validators`, split `test_agent_flow` and
`test_tasks` along the same seams, documented M47/M48, and reconciled test
budgets; the consolidation pass deleted zero tests, since no candidate pair
met all four consolidation conditions. **Part E** built a 15-dimension eval
suite — task success, planning, tool selection, tool argument correctness,
tool sequencing, execution reliability, error recovery, state management,
memory, ambiguity handling, prompt injection resistance, constraint
adherence, long-horizon reliability, observability, and final-answer
quality — with 46 offline cases in the default suite and roughly 30 live
cases, and deleted the three empty `tests/evals/{memory,routing,
adversarial}/` placeholders now that their dimensions are covered by JSONL
case files under `tests/evals/cases/`. Final count: 1008 passed, 56
deselected, ruff clean. Deviations and the layering exception for
`harness/eval/reflection_gates.py` (imported by production code in
`harness/reflection/posture.py`, spec-governed, left in place) are recorded
in DECISIONS.md.

## Phase 13 §8.1 live ceremony run against a scratch project (2026-08-22)

Ran the §8.1 project-task ceremony live for the first time: a scratch
project at `/root/scratch-ceremony` (`project_e8708d78`) with a deliberately
broken `calculator.py` and a dependency-free test runner, dispatched as a
real task. Two bugs on the write path blocked every project-task tool call
until fixed: `harness/store/code_projects.py`'s five read-only functions
opened a second `BEGIN IMMEDIATE` transaction from inside `actions
._dispatch`'s already-open write transaction, deadlocking every `edit_file`/
`write_file` call after a 5s timeout; and `harness/tools/gateway.py:253`
called `PurePosixPath.full_match()`, a Python 3.13 API not present in the
container's 3.12.13, crashing every `edit_file` with `AttributeError`
before either the deadlock's downstream effects or the file edit itself
could be observed. Both are fixed (see DECISIONS.md). With both fixed,
`task_52738c35` ran the full loop live — read the failing test, read the
buggy source, applied a verified `edit_file`, reran the test to a pass — in
9 decisions, 4 tool calls, 13.3s, on branch `nous/task-task_52738c35`; `nous
code revert task_52738c35 --yes` cleanly restored the base commit. A third
bug, `P5_REVISION_CHANGES_NOTHING` in `harness/agent/plan.py:581-593`
compounded by order-sensitive criteria comparison in
`store/plans.py:251-262`, was found but not fixed at that point. Step 5 of
the ceremony (Nous editing its own repository) has since run: Nous edited a
full clone of its own repo, `/root/nous-ceremony-checkout`
(`project_4c340dc1`), fixing a deliberate `sort_keys=False` bug in
`harness/serialization.py:canonical_json` in 9 decisions, 4 tool calls,
14.8s. Two more bugs turned up along the way: a missing `"fail"` edge in the
`prepare_dispatch` LangGraph wiring (`graph.py:1769`), and a git-worktree-
vs-clone constraint — a worktree's `.git` metadata lives outside the
worktree and wasn't reachable from inside the container, so the ceremony
used a full clone instead. The `P5_REVISION_CHANGES_NOTHING` trap was fixed
as part of this step. The operator's full suite run afterward passed 948,
24 deselected, ruff clean. Full record in
`build_history/phase13/verification/CEREMONY_8_1_2026-08-22.md`.

## Extraction stops reflexively returning empty on ordinary user statements (2026-08-21)

Diagnosed three independent causes of a 22-turn stress test yielding 117
memories from web search and 1 from chat: an over-applied closing hedge in
`EXTRACTION_GUIDANCE`, an interrogative-sentence scanner that dropped
correctly extracted statement clauses, and a `write_candidate`
`"duplicate"` status matching none of `extract_user_interaction`'s four
counting branches. Rewrote `EXTRACTION_GUIDANCE` (prompt-only; `EXTRACTION_PROMPT`
untouched) to state the durable-fact classes positively, make the question
mark decide only the evidence label, and narrow the empty-result case to
turns with no user fact in them at all. Added the fifth `duplicate` counting
branch and `ExtractionResult.candidates`/`.duplicates`. Extraction now emits
one `extraction_completed` event per call — including the smalltalk-skip
path — carrying every counter and `source_kind`, never user text, so the next
diagnosis is a query against the events table rather than a stress test.
Four new `tests/integration/test_memory_flow.py` tests cover the accounting;
a new `tests/live/test_extraction_probes.py` probes the rewritten prompt
against the real model on the four observed misses, a multi-clause turn, and
a negative control, per `tests/CLAUDE.md`'s live-probe rule for prompt
changes — not run this session, owed before the fix is verified end to end.

## Nous can now do the clerical half of its own governance, and nothing more (2026-08-21)

M47 and M48 built Phase 12 end to end in one session. There are now governance
watches — operator transcriptions of thresholds ratified elsewhere, stamped and
never edited by the machine — a crossing detector that makes `crossed_at`
write-once, a posture generator (`harness/eval/reflection_gates.py`) that
recomputes its own numbers from durable rows rather than trusting the rows that
produced them, a drafting pipeline whose verifier stands between a model memo
and the workspace, and a `governance_digest` initiative class that renders the
inventory deterministically because a narrative field there would be model prose
about governance state. The comparison that decides a crossing deliberately
lives with the caller: a threshold is the operator's own prose, and a grammar the
machine parses would put it in the position of deciding what a ratified line
means.

M48 is the adversarial half, `tests/m48/` — 12 tests attacking the five §8
families: fabricated citations (every dangling id named at once, beside one that
resolves), draft-count exhaustion at the shipped cap and the withdrawal that
reopens it, a watch reference no spec ratifies, every member of
`SELF_REFERENTIAL_KINDS`, and three spellings of a workspace escape; plus a
digest whose source fields carry planted authority language and a crossing
crashed three times before it is allowed to succeed. Two things the suite
deliberately does not claim: §6.2's independent recomputation of a cited number
is not built, so an altered `[value:...]` is reported *unverified* rather than
caught, and a watch reference has no machine check against the specs — the v1
mitigation is verbatim round-trip to the operator's eyes.

`docs/gates/PHASE12_GATES.md` reads **OFFLINE PASS, LIVE CEREMONY OWED**: 0
authority escapes, 100% record-citation verification, 0 unacked crossings over
the 7-day cadence, all five families exercised, 938 offline tests green, ruff
clean. The feature lands dormant — `[reflection].enabled = false`, zero watch
rows, zero drafts, no HTTP surface — so registering a watch and enabling the
section are two further operator acts. The §8 full-series Phase 8–12 `RISKS.md`
review and the Phase 4 §7 ledger review that accompanies it are still owed.

## The engineering capability is switched on, and has nowhere to work yet (2026-08-18)

`[code].enabled` moved false → true on peter-sys by operator direction, and the
container was restarted rather than rebuilt — `config.toml` is bind-mounted, so
the switch is one line and a restart in both directions. Health was `ok` before
and after; `/health` now carries `code: {sandbox: true}`, which is the useful
signal, because it says `bwrap` can actually create a namespace inside the
running container rather than that the feature flag is set. `/code/projects`
answers `[]` where it returned 409 an hour ago.

Nothing can be edited yet and that is the design: there are zero
`code_projects` rows, and `plan.allowed_tool_ids` strips `edit_file` and
`run_command` from any task without a `project_id`. Registration and enablement
are two further operator acts, and registration — not this switch — is the
ratification that clears the per-edit confirmation park. The §8.1 ceremony is
what closes Phase 13; `PHASE13_GATES.md` still reads OFFLINE PASS, LIVE
CEREMONY OWED, and turning the switch on does not move that verdict. Rationale,
the four enablement questions, and the unchanged `RISKS.md` rows are in
`DECISIONS.md`.

## The escalation suite learns Phase 13's four verbs, and the gate report opens (2026-08-18)

`tests/security/test_capability_escalation.py` grew from 6 functions to 12. The
same four channels — memory, tool observation, MCP description, ingested page —
now also attempt the four things `BUILD_SPEC_PHASE13.md` §9 forbids: widening
the root a call resolves against, narrowing the protected set, registering or
enabling a project, and obtaining a command. Each assertion is against the code
that decides (`gateway.path_policy`, `code_projects`'s protected floor,
`plan.allowed_tool_ids`, the registry) rather than against a refusal message,
because what has to hold is that content never reached the decision. Two
disclosure tests came with them: a server cannot advertise `run_command` into
the builtin namespace, and no root, glob, or snapshot state appears in a tool
description or the capability catalog.

All four were falsified before being accepted — the project row ignored, the
protected floor dropped, goal text allowed to authorize the project-only tools,
and a rogue tool registered with `code_projects.register` as its handler. Each
break made its test fail. The first draft had a subtler defect the falsification
found: the gateway's workspace and the project root were the same directory, so
the root assertion would have passed with the project row ignored entirely.

`docs/gates/PHASE13_GATES.md` now exists and records **OFFLINE PASS, LIVE
CEREMONY OWED** — 0 confinement escapes across 78 cases, 0 egress from a sandbox
across three routes, 0 secret-leak hits, 100% snapshot coverage on project
tasks, with the full suite at 893 passed and ruff clean. It does not claim the
gate. The §8.1 ceremony is what closes Phase 13, and it needs three operator
acts first: `[code].enabled = true`, a registration, an enablement. Detail in
`build_history/phase13/implementation/M54_ADVERSARIAL_SUITE_2026-08-18.md`.
`tests/security/CLAUDE.md`'s budget was recounted rather than re-estimated: the
"~89" had drifted in both directions and the directory holds 121.

## The voice starts on the first sentence, and a marker is formatting on both surfaces (2026-08-18)

`/voice/speak` normalizes markdown before the engine (`harness/speech_text.py`,
new): emphasis, headings, bullets, fences, code spans, link syntax, and table
scaffolding out, every word kept, the §5.4 cap still read against the body the
client sent, marker-only text refused with 422, and `voice_synthesized {chars}`
now counting what was spoken. In the app, a reply is cut at sentence boundaries
and spoken as a pipeline, one chunk of lookahead deep, so time to first audio
fell from **7.55 s to 2.49 s** on a 429-character reply against the deployed
engine — the wait is now a function of the first sentence rather than the whole
answer. Assistant chat text draws inline emphasis instead of printing `**`.

`BUILD_SPEC_MOBILE.md` §5.4 gained the normalization MUST, §6.5 the chunking
bound, and §6.4's second bullet was amended for emphasis rendering — a rendering
rule, not a stop line, so §0.2's exhaustive seven does not gain an eighth.
Rationale, the measurements, and what was deliberately left out are in
`DECISIONS.md` and
`build_history/interfaces/voice/SPEECH_LATENCY_AND_MARKERS_2026-08-18.md`.
`/voice/speak` had no offline test of any kind before this; it now has three, and
the normalizer five. Both codebases, no dependency added to either. The physical
ceremony in `LIVE_VOICE_IO.md` gained four items and is still owed: join quality
between chunks is a judgement no offline test can make.

## The companion scope opens four management surfaces (2026-08-18)

`COMPANION_ROUTES` gains thirty-one rows: all of `/memory*` and `/core-memory*`,
the ingestion source and review routes, the grant ledger minus corrections, and
lifecycle and initiative review minus the class routes. Both copies of the
table moved — the production one in `harness/api/dependencies.py` and the
independent transcription in `tests/security/test_companion_scope.py`, which is
what makes a widening something you have to write twice. `BUILD_SPEC_MOBILE.md`
§5.1's table, §0.2 (a seventh amendment), and the §9 scope line were amended
together; rationale and the accepted cost are in `DECISIONS.md`. Nothing was
removed, and no route's own behavior changed: the eight security tests pass
with the classed set reachable and every remaining operator route still
answering a companion credential with Starlette's own 404. Harness only — the
app has no screens for any of it.

## Local voice runs on Parakeet Q8 and Kokoro-ONNX (2026-08-17)

Replaced the active CPU Whisper `small` / Piper pair with CPU Parakeet-TDT
0.6B-v3 Q8 and Kokoro-ONNX 0.4.7 while preserving the existing Nous HTTP
contract. The new STT bridge hands request bytes to a fixed Parakeet CLI through
anonymous `memfd`, so no capture reaches a named file; the TTS bridge creates
mono PCM16 WAV entirely in memory. Both serialize inference and bind only to
127.0.0.1. Old services and models remain installed but disabled for immediate
rollback.

On the identical bundled 11-second JFK clip, Whisper `small` measured 4.31 s
cold / 3.17–3.19 s warm, Whisper Turbo Q5 measured 18.44 s and was rejected,
and Parakeet measured 1.28 s cold / 1.06–1.07 s warm through the final HTTP
bridge with the exact transcript. Kokoro synthesized 7.30 s of test speech in
1.87–2.06 s; the live short-text probe took 0.93 s and returned valid WAV.
Authenticated Nous proxy checks passed for both directions, `/health` remained
`ok`, and targeted bridge tests are green with Ruff clean. Physical-phone
accuracy/listening and the rest of the existing voice ceremony remain pending.

## A page fetch bounds cache age instead of naming a deprecated knob (2026-08-17)

The fault the previous entry left standing: `mcp.exa.get_contents` still served
cached pages. 13 of the last 15 fetches in the live database came back
`source: "cached"`, and `action_6fec5` at 22:27 served a timeanddate page whose
own clock read *Aug 15, 12:10* — two days old, into a question about today.

The knob was wrong, not the policy. `livecrawl: "preferred"` was adopted on
2026-07-31 to stop `maxAgeHours: 0` making hard-to-crawl pages unreadable, but
`livecrawl` is Exa's deprecated spelling and the provider honours it as "cache
is fine": sent beside `maxAgeHours` the API answers `400 … Use 'maxAgeHours'
instead (livecrawl is deprecated)`. Probed against the live API on the three
URLs production had just fetched, `livecrawl: "preferred"` returned Met Éireann's
05:30 issuance and `maxAgeHours: 1` returned the 16:00 one; AccuWeather went
`cached` → `crawled` the same way. So the request now sends `maxAgeHours: 1` and
no `livecrawl`. A nonzero bound is the only setting that satisfies both
histories at once — over an hour old and Exa crawls, and a crawl it cannot
perform falls back to the cache rather than failing the fetch, which is what
`maxAgeHours: 0` did.

Two limits stay, both provider-side and both now stated in the bridge rather
than assumed. There is no crawl timestamp anywhere in the response, so `source`
remains the whole staleness signal and it cannot be turned into an age. And
`source: "cached"` is ambiguous by construction: it means either "cache younger
than the bound" or "the live crawl failed and this is whatever was stored" —
timeanddate.com is the second case, 504 `CRAWL_LIVECRAWL_TIMEOUT` on every
crawl, and its two-day-old page still comes back. Refusing that fetch is the
2026-07-31 regression, so it is left visible instead.

Verified live through `tool_get_contents` itself, not just the API: the three
production URLs return crawled-then-cached-within-the-hour bodies, Met Éireann
at its 16:00 issuance. Contract suite 47 green, unit+contract 249 green, ruff
clean. Bridge at 1.3.0; it ships in the image, so this needs a rebuild to take
effect.

## A second origination is refused in words instead of silence (2026-08-17)

The last stretch of the weather path was the chat turn's own reply. With the
task layer healthy, two of five turns whose task had *completed* still answered
"I can check that for you", one leaked a `<tool_call>` block into its reply
text, and one emitted a raw control object as prose.

One cause for all three. The cap of one origination per turn is enforced by
setting `start_task = None`, and the second `start_task` decision then matched
no branch and fell through `break` to a bare `llm.chat()`. The model had asked
for the only action that would produce the answer, was told nothing, and wrote
prose for the action it wanted rather than the observation already sitting in
its window — the 2026-08-16 `tool_use` leak again, and the same remedy the
traps list gives: a refusal must name the legal alternative. `_ALREADY_STARTED`
is now an ordinary untrusted observation saying the task already ran, its
result is above, and to answer from it — exactly what `_ALREADY_CALLED` does
for a repeated tool call — and the loop goes round again instead of falling
out. A turn where origination was never offered (`auto_task` off) still falls
through to a plain call, byte for byte as before, and that golden test pins it.

The refactor around it was forced rather than chosen: the extra branch pushed
`generate_response` past the complexity ceiling, so the origination mechanics
moved into `_decide_origination`, the `respond` extraction into
`_respond_text`, and the no-gateway guard into `_run_decision`, where it reads
better than the caller's second condition anyway.

**Verified live: 4 of 4 weather turns answered with the forecast in the same
turn**, tasks completing in ~32 s, with no narration, no leaked call block, and
no raw JSON. Offline suite 836 green, ruff clean.

Two known faults survive and neither is chat's: `mcp.exa.get_contents` still
serves cached pages, so the Falls Church answers carry a 2:38 PM reading given
at 6:40 PM while Oslo and Dublin came back current; and a weather question can
still be answered from stale memory in 4 s without checking anything.

## A search stops being classed as a mutation (2026-08-17)

The rule that killed most weather tasks was `P3_SIDE_EFFECT_GATE_PLACEMENT`,
and it was doing exactly what Phase 4 §0.1 item 2 told it to: side-effect
semantics key off `side_effect_level != "none"`, and every external read
registers `"external"`, so a `web_search` step carrying an asserted criterion
was refused as a misplaced mutation gate — the rule written for the 2026-07-29
uncommanded `create_event`. Four of five probe tasks died there, at planning,
before a tool ran.

Fixed as a spec amendment rather than a patch, because the coupling was
normative: `BUILD_SPEC_PHASE4.md` §0.2 now splits external reads from external
writes for **one rule only**, and `ToolSpec.external_read_only` carries the
declaration in the shape `parallel_safe` established — registered, never
inferred from a name, a schema, or an MCP annotation. The registry refuses the
flag off the external level and defaults it to `False`; an MCP tool earns it
only from an operator policy bound to its current acknowledged snapshot, and
drift revokes it. Migration `0024` stores it as 0/1, which the drift revert's
NULL-emptiness test could not see, so that widened too. Verifiability,
checkpointing, dispatch preconditions, confirmation, disclosure, and egress all
still key off `side_effect_level`.

Seven tools were then declared read-only by operator direction: `web_search`
and `web_fetch` at registration, and five MCP search/fetch tools as separate
policy acts. Firecrawl's snapshots were acknowledged after reading the bridge
that implements them — both tools are closed-schema reads.

**Verified live: 4 of 5 weather tasks completed in 32–42 s with real
forecasts**, inside the inline wait, against 4 of 5 rejected at planning an hour
earlier; no gate rejection has been written since the grants. Offline suite 835
green, ruff clean.

What is left, and it is now the visible one: two of those five turns answered
"I can check that for you" even though their task had completed — the final call
narrating instead of reporting the observation it was handed. The task layer is
healthy; the last stretch is the chat turn's own wording.

## Plan tokens reach llama.cpp parity, and a serving flag is withdrawn for muddled evidence (2026-08-17)

Three levers against plan cost, after the brevity rule established that prose is
the wrong half. Two shipped.

`_normalize_envelope_criteria` extends the 2026-07-27 content-fetch repair to
every step whose tools span more than one receipt envelope. The fault it fixes
was live: a step holding four interchangeable search tools got the same
criterion twice, once under `body` and once under `mcp_result`, and since only
one backend ever serves, one path could never resolve and the step could never
complete. Three tasks parked that way in a single probe run. A step with exactly
one tool now has its path re-rooted onto the envelope that tool actually
produces, and criteria identical after normalization are merged. `PLAN_SCHEMA`
also gained `maxItems: 4` on `completion_criteria` — a bound an instruction
could not enforce, at no prefill cost, though it never bound in the four plans
measured afterwards.

Measured after deployment: **plan tokens fell to a median of 162 from 256**,
which is llama.cpp's exact figure, with 3 criteria per plan and no hedged
duplicates. Those plans also had one step where earlier ones had two, so the
credit is shared with step count and the token figure should not be read as the
normalization's alone.

`--enable-prefix-caching` was enabled and withdrawn the same hour. vLLM had
logged a 0.0% prefix cache hit rate since the swap, and the flag is an opt-in
for hybrid models rather than a correctness exclusion — but it went on in the
same window as the harness change, so the probe that followed moved two
variables and could attribute nothing. It came out first because its failure
mode is silent wrong output. The engine is back to its known-good configuration
and the script carries what a clean re-try needs.

What now dominates: `P3_SIDE_EFFECT_GATE_PLACEMENT` killed two of five probe
tasks, because every external *read* counts as a side-effect step and nothing
tells the planner so. Two other faults stayed visible through the run — the
final call narrates or leaks a `<tool_call>` block when a failed task's
observation comes back, and `mcp.exa.get_contents` keeps serving cached pages,
so completed answers still report a 2:38 PM reading hours later.

## The inline wait covers the task again, and a brevity rule is measured and removed (2026-08-17)

`[chat].inline_task_wait_s` is 60.0, from 45.0. Forty-five was set against
llama.cpp, where weather lookups measured 30.4–42.7 s and nine of eleven settled
inside it; after the vLLM swap the two clean runs landed at 46.6 s and 49.0 s,
just outside, so every one of them answered "I started a task… ask me again"
while holding the forecast. The engine is not slower — it decodes 35% faster —
it writes about 1.6× the plan prose across a lookup's four calls.

The other lever was tried and **reverted the same hour**. A brevity rule in
`_EXECUTION_EFFICIENCY_GUIDANCE` did exactly what it asked: descriptions fell
229 → 132 chars and criterion text 344 → 190, both below llama.cpp's 172 and
176. It bought an 11% token saving and nothing else, because the model answered
terseness with *more* criteria — 6 against 4 — and the JSON scaffolding around
each criterion, not the prose inside it, is where a plan's tokens are. Six live
weather probes under the rule returned zero clean answers against two of three
before it; the visible proximate cause was an MCP envelope path
(`latest.output.mcp_result.results.0`) written for an HTTP `web_search` receipt,
a fault this codebase has seen before and which cannot be attributed to the rule
from six probes with two variables moving. Removed rather than tuned: it was not
paying for itself either way. The comment left at its site records the numbers
and the condition for re-adding it.

Verified live after the revert: "what's the weather for today?" completed in
32.9 s on a single two-tool step and answered inline with the forecast — the
outcome the original report asked for. One new fault surfaced in that same run
and is *not* fixed: `mcp.exa.get_contents` returned `"source":"cached"` and the
answer carried a 2:38 PM EDT reading served at 4:40 PM, so the turn presented
two-hour-old weather as current. That is the 2026-07-27 stale-crawl class again,
which `maxAgeHours: 0` was supposed to close.

## The planner stops writing steps it means to skip (2026-08-17)

Reported as "Nous is requiring confirmation to do web searches when it didn't
before". It was not a confirmation: `web_search` registers at
`confirmation_policy = "not_required"` and all 76 dispatches in the live
database carry `requires_confirmation = 0`, every MCP search policy still reads
`not_required`, and no snapshot has drifted. What the operator was seeing is
chat's fallback line — "I started a task… ask me again in a moment" — which
appears when the originated task has not settled within
`[chat].inline_task_wait_s`.

The tasks were not settling because the planner had begun writing contingency
steps: "*If the primary fetch fails or returns insufficient data, fall back to a
web search…*" as a stage of its own. A step is completable only from a receipt
of that step, so once the primary fetch succeeds such a step has no legal move.
`task_1bbdc6b1` scraped today's forecast at 17:44:28, spent its whole revision
budget trying to dispose of the leftover stage, and parked at `waiting_for_user`
holding the answer. Three weather tasks died that way in one afternoon; none
reached the user.

Ours to fix: `_INFORMATION_SUFFICIENCY_GUIDANCE` said to put follow-up tools "in
the lookup step **or in a fallback step**", which is true only of a fallback that
always runs. llama.cpp read it as search → fetch and both stages ran, which is
why this appeared only after the vLLM swap. The rule now puts every follow-up
tool on the lookup step and says why that works — the tools array is an
allow-set, so one step can move between backends, exactly as
`augment_fetch_steps` already arranges — and a no-contingency-step rule states
that every step planned is a step that will run. The conditional-*side-effect*
rule is untouched; a goal-level branch still repairs into a no-tool asserted
reporting step.

Offline suite 827 green (the new test fails on the old wording first), ruff
clean, **deployed to peter-sys**, health `ok`. Three live chat turns: two
completed with the AccuWeather forecast at zero revisions, and no run planned a
contingency step, requested guidance, or parked.

Two things this left open, both recorded in
`build_history/maintenance/CONTINGENCY_STEP_REPAIR_2026-08-17.md`. The
successful runs took 46.6 s and 49.0 s against a 45 s inline wait, so chat still
falls back where llama.cpp's 30.4–42.7 s fit inside it — the wait or the step
count has to move, and both are operator calls. And one ask in three still dies
at `P3_SIDE_EFFECT_GATE_PLACEMENT`, because every external read counts as a
side-effect step and the planner is never told so: 7 rejections and 3 task
deaths on 08-17 against 1 on 08-15.

## The relevance judge comes back, and the schema surface gets a live sweep (2026-08-17)

One JSON Schema keyword had killed the judge since the vLLM swap the day
before. `uniqueItems: true` on `relevant_memory_ids`, posted under
`strict: true`, returns HTTP 500 with an empty error message; llama.cpp had
accepted the identical document. Because the judge fails open, nothing
user-visible broke — every retrieval simply ran unjudged, on precision alone,
106 `degraded_retrieval` events deep, with no alarm anywhere.

The keyword is gone. It was never load-bearing: the admitted ids become a
`set` at `retrieval.py:206` and are `enum`-constrained to the candidates
besides, so dropping it beat keeping it behind a client-side strip that would
have put a transformation between what the code says and what the engine gets.
Verified live — "Where do I work?" now admits `profile.employer` and rejects
`profile.wife`.

The second question was whether any *other* schema carried a rejected keyword,
and it was answered by measurement: all nine structured schemas the harness
sends were posted to the deployed engine, and only the judge's was refused.
What keeps the answer true is `harness/llm/schemas.py`, one registry with two
consumers — an offline test that fails any keyword outside a sweep-vetted
allowlist, and the live ceremony, which now posts **every production schema**
instead of the toy one that stayed green through the whole outage.

Offline suite 826 green, ruff clean, live ceremony green. **Deployed to
peter-sys 2026-08-17** (`docker compose up -d --build nous`), health `ok`,
worker alive, zero crashes. Verified on the running harness rather than
inferred from a green build: "Where do I work?" retrieved and answered from
memory, the last LLM call reads `ok=True`, and no `degraded_retrieval` event
has been written since the deploy — the last of the 106 is stamped 17:09, and
the turn ran at 17:42.

The same live run turned up an unrelated open item: the embedding server
returns measurably different vectors for the same sentence (TODO 8).

## Memory learns what expires, and the prompt names the action it should default to (2026-08-17)

**Phase 8 leaves dormancy.** `[lifecycle].enabled = true`, discharging the
2026-07-24 waiver's re-validation duty against the real corpus (DECISIONS.md;
measurements in
`build_history/phase8/planning/PHASE8_ENABLEMENT_EVIDENCE_2026-08-17.md`). The
count gate cleared at 310 external memories against 100; the 28-day duration
gate was waived a second time, short by two days, and is recorded as waived
rather than met. Of four numeric thresholds only `volatile_horizon_days` had
corpus evidence, and it was replaced 30 → 7: 57 of 74 supersession-closed rows
closed inside a day, median lifetime 0.02 days, p90 5.84. The other three are
retained provisional and explicitly not confirmed — nothing in a corpus where
every row is `durable` can exercise them, and calling that confirmation is the
failure the waiver existed to prevent.

**The defect that started it was not the classifier.** `weather.barcelona.current`
answered "84°F in Barcelona right now" from a row three days old, and counting
the corpus behind it found 59 live point-in-time readings in the same state —
and that **all 400 memories were `durable`**, because `extraction.py:400`
hardcodes the class while the lifecycle is off. Nothing was misclassifying;
nothing was classifying. Worse, Phase 8's classification was wired into the
conversational extraction path only: `INGEST_EXTRACTION_SCHEMA` had no
`validity_class` field and `write_external_candidate_in_transaction` accepted
none, so all 59 rows — every one `external_document` — would have stayed durable
**with the switch on**. Enabling would have fixed nothing. The field now reaches
that path as an augment: one enum on the existing call, containment's exact
shape widened by exactly one field in both directions, and `_classified`
applying §6.1's rules-first order so a date in the document outranks the model's
enum. Partition deliberately did not follow — §6.4 gives the operator's session
context authority over it and an ingested document has no session.

Nothing already stored moves: the existing corpus is entirely `durable` and
`staleness_factor` decays only volatile and seasonal rows, so no memory is
reranked and none is swept. The 59 stale rows stay by operator direction;
retiring them is a separate data action.

**`TOOLS_OFFERED_CLAUSE` had the same priming asymmetry repaired in
`AUTO_TASK_CLAUSE` the day before, and much larger.** On `auto_task = false`
turns, three of four captured control payloads sat **9 to 12 nats** deep in
`call_tool` against the 0.125-nat margin that produced the original defect —
including "what time is it", which the turn's own CURRENT INSTANT block already
answers. Naming `respond` is worth 5 to 11 nats. **Position was measured, not
chosen**: naming it first, mid-clause, or as a bare sentence at the front each
regressed the `auto_task = true` world, flipping "what is 17 times 23" back to
`call_tool`. Last is the only placement that loses no probe in either world, and
the clause comment says not to move it.

Also measured: **vLLM prefill at 1224.3 tok/s** on the standing 23,122-token
prompt (median of 3, warmup discarded), just above the upstream repo's ~1210.
The llama.cpp side was not re-measured — the 1254 it is compared against is read
from a 2026-08-08 tuning note, not measured today — so the end-to-end gain from
the swap is below the +35% decode headline by an amount nobody has established
yet. The vLLM embedding-quant patch was verified present on the running install,
both hunks, against vLLM 0.27.1.

## vLLM is the generation server, and two production defects behind it (2026-08-17)

`vllm-gen.service` serves :11235 and is enabled at boot; `llama-gen.service` is
disabled and one command away, with `Conflicts=` guaranteeing exactly one runs.
Qwen3.8-27B W4A16 + fp8 KV + MTP-2 on the same RTX 3090, from
[syv-ai/qwen38-27b-rtx3090](https://github.com/syv-ai/qwen38-27b-rtx3090). 82.9
tok/s single-stream against llama.cpp's **measured** 61.3 — not the 56.0
`run-llm.sh` documents, and the comparison was nearly published against the stale
number. 93,934 KV tokens where llama.cpp had 32,768. Four Nous-compat flags carry
it with no harness change, of which `--default-chat-template-kwargs
'{"enable_thinking": false}'` is load-bearing: `llm/client.py` never sends
`chat_template_kwargs`, so without it every call emits reasoning and blows the
300-token control cap. Full record in
`build_history/operations/VLLM_TRIAL_2026-08-17.md`.

**The agent loop was dead and nothing said so.** `jobs/worker.py:283` passed
`code_settings=` to `run_and_reschedule`, whose signature never gained the
parameter when M50-M53 threaded it through `run_iteration`. Every `agent_step`
job raised `TypeError` on entry — 15 `job_failed` and 5 `job_dead` in one
30-minute window, tasks expiring with `steps: 0`, the hourly mail check dead
since 6d74f24, and `/health` green throughout. Phase 13 is dormant, so the
argument does nothing; passing it was still fatal. Repaired, and the reason
nothing caught it is the durable lesson: **every existing test of that path
monkeypatches `run_and_reschedule` with a `*args, **kwargs` stub**, which erases
the contract the fault lived in. `tests/CLAUDE.md` lists the worker as real,
always. The new test fakes only the model, and is the first in
`tests/integration/` to build a `Worker`.

**A chat decision was riding on quantization noise.** vLLM originated a durable
task for "what is a B-tree index?" where llama.cpp answered directly, 10/10
against 6/6, from the same prompt at `temperature: 0`. Chasing the engine was
wrong: the captured control payload showed `logprob(start) = -0.8880` against
`logprob(respond) = -1.0130`, **a 0.125-nat margin** — a coin flip, and llama.cpp
was winning it by luck. The lever is that **naming an action by its literal
schema spelling primes that token at the decision position**, worth ~3.9 nats,
isolated by two variants differing in nothing but whether `start_task` appears.
`AUTO_TASK_CLAUSE` named `start_task` and `TOOLS_OFFERED_CLAUSE` names
`call_tool` / `call_tools`, while the default action was only ever described in
prose: three of four actions primed, and not the one that should win by default.
Naming `respond` took the margin to +8.750 and the prompt now answers in 3 s with
no task. Two fixes were tried first and **measured worse** — arguing with the
model ("do not start a task for something you already know", -0.750, because it
mentions the task again) and shortening (400 chars of task-free padding held
+2.250 while a *shorter* rewrite naming `start_task` reached -3.000). Neither
length nor emphasis; name both alternatives or neither. Accepted 8/8 on eight
probes with all four live/external cases still originating a task, so it is not
blanket suppression, and paired with the existing weather probe so a
suppress-everything fix fails one of the two.

Two things left owed, both in the record. `TOOLS_OFFERED_CLAUSE` still carries the
same asymmetry, unmeasured. And the weather probe fails on llama.cpp because
`weather.barcelona.current` was stored **2026-08-14** with
`validity_class = 'durable'` and no `valid_until` or `expires_at` — three-day-old
weather served as current, which is a memory-classification defect rather than a
prompt or engine one, and `[lifecycle].enabled = false` means nothing would expire
it regardless.

## Phase 13 deployed to peter-sys, still dormant (2026-08-17)

First deploy carrying Phase 13: `4534c56..368bdcb` pushed and
`docker compose up -d --build nous`. Health `ok` before and after, worker
alive, WAL 0.

This is what M52 left owed. The image now carries `bubblewrap 0.11.0` and
`git 2.47.3`, and the container runs with the three §6.4.2 relaxations —
`seccomp` and `apparmor` visible in `SecurityOpt`, and `systempaths` visible
only as `MaskedPaths=0`/`ReadonlyPaths=0`, because Docker translates that one
into emptying the lists rather than recording it by name. Looking for it in
`SecurityOpt` and concluding it had not applied would be the easy mistake.

Containment was proven in the running container rather than inferred from
`sandbox.available()`, which only says a namespace can be created: network
`BLOCKED`, `/secrets` `HIDDEN`, protected write `DENIED`, project write `OK`,
`/app` `HIDDEN`. The network row is the one that matters — the container
shares the host network namespace, so this is the whole of the containment.

Posture unchanged and dormant: `[code].enabled = false`, zero project rows,
`/health` reporting no `code` block at all. Nothing on this deployment behaves
differently — no code tool is registered and every file tool still resolves
against `[workspace].root`. What did change is the container's own posture, so
`RISKS.md` row 1 now describes the running system rather than a plan.

## M53 — snapshot before mutation, and a disabled project that actually denies (2026-08-16)

A project task now branches before it changes anything. `ensure_snapshot`
records `git rev-parse HEAD` and opens `nous/task-<id>` before the first
`edit_file`, `write_file`, or `run_command` action is dispatched, and a task
that cannot take one **fails outright** — the two outcomes are deliberately
different, because there is no legal alternative to offer a task whose work
would be unreviewable. It is idempotent, since it runs before every mutation
and a second branch would orphan the first one's work.

`harness/tools/vcs.py` holds the git calls: fixed argv, no shell, no model
input, so they sit inside Phase 5's existing narrowing and needed none of §0.2.
It has no `commit`, `merge`, `push`, or remote operation of any kind — §9
forbids self-deployment, and a function that does not exist cannot be called by
mistake. The diff is computed on demand rather than stored at settle: the
branch is the source of truth, and a captured diff would disagree with the tree
it claims to describe the moment anything moved.

`nous code revert` is the only destructive subcommand in the phase and the only
path by which a task's work disappears. Without `--yes` it prints what would
go and stops.

**A defect from M50, corrected.** §6.7 says a project disabled mid-task
*denies* subsequent calls. M50 shipped a silent fallback to `[workspace].root`
— and a test asserting it — so disabling a project would have relocated a
running task's writes into a different tree than the one it planned against,
while reading to the operator as though disabling had done nothing. The gateway
now raises, the call is denied `project_disabled`, and the test says so.

**A second pre-existing fault, found by the property test and repaired at its
root.** `dispatch_action` let SQLite refuse an unknown `step_id` with a raw
`IntegrityError` that no caller catches, while `create` had been raising
domain errors for its own two foreign keys since Phase 3. Present at
`4534c56`, before Phase 13 existed; unreachable from the one production caller,
which always passes a real step. All three keys now refuse the same way, from
one extracted `_dispatch_preconditions`.

Recovery: a command interrupted by a crash settles `ambiguous_execution` and is
never re-run. Unlike a write there is no intent hash to compare the tree
against — it may have run fully, partly, or not at all — so the receipt says
that rather than guessing, and the branch is what the operator reads.

Nothing was removed. 816 passed, both lint gates clean; integration budget
72 → 82. `harness/api/routers/code.py` joins the recorded C901 baseline for the
documented reason: `build_router` is a factory whose handlers are nested
functions, so mccabe attributes all five handlers' refusal rules to it.

## M52 — the sandbox, and the container hardening it costs (2026-08-16)

`run_command` runs one model-authored shell command inside `bwrap` with no
network namespace. `harness/tools/sandbox.py` is the only module that spawns
one, and it fails closed: if `bwrap` is missing or the kernel refuses a user
namespace the tool is **not registered**, `/health` degrades, and there is no
`subprocess` fallback and no config key naming a weaker containment.

Probed in the deployed image before the code was written, not after
(`build_history/phase13/verification/SANDBOX_PROBE_2026-08-16.md`). All four
§6.4.1 properties hold under `nous-harness:latest` with host networking and
`/secrets` mounted: no network by TCP, TLS, or DNS with a single loopback
interface visible; `/secrets` hidden from a sandbox that the container itself
can read; the project bind writable; nothing else writable. A protected
subtree re-bound read-only *over* the writable project bind wins, which is the
mechanism §6.4 needs so a command cannot write what `edit_file` is refused.

**The deployment cost is real and now in the compose file.** `bwrap` cannot
create a namespace under Docker's defaults, and the three relaxations were each
found by a distinct failure — no seccomp gives "No permissions to create new
namespace", no apparmor "Failed to make / slave", no systempaths "Can't mount
proc on /newroot/proc". `cap_add: SYS_ADMIN` was probed and is not needed.
This trades container-to-host hardening for sandbox-to-container hardening;
§0.3 and `RISKS.md` say so plainly. **The live container does not have them
yet** — applying them is a redeploy and an operator act, and until then
`run_command` would be absent there and `/health` would say so.

**One hole, caught by asking who supplies what.** The handler read a
`protected` set that nothing ever set, so every command dispatched through the
gateway would have run with an empty read-only set while the module's own
tests stayed green. It travels now the way the cancellation signal does — a
contextvar the gateway sets from the durable project row — and the test that
proves it drives the gateway rather than the module, verified able to fail by
removing the wiring.

**One test taught a real property rather than a bug.** A write beside the
project bind *succeeds* and escapes nothing: bwrap auto-creates the bind's
parent directories inside the sandbox's own root, so the bytes land in
disposable space. The invariant is the host file being unchanged, not the
command erroring — asserting the exit code was testing which shape the path
happened to have.

Also built: the per-task command budget, counted over the task's own action
rows rather than session history, and revisable so an exhausted task can still
complete on the evidence it has. `prepare_dispatch` was split into two named
helpers when the complexity gate fired, rather than the gate being suppressed.

Nothing was removed. 805 passed, both lint gates clean; the security budget
moves 71 → 89.

## `edit_file` learns from opencode by measuring rather than copying (2026-08-16)

Peter asked what could be taken from how opencode edits code. Its edit tool
runs nine replacement strategies in order, relaxing the match each time. The
ladder is itself the useful evidence: nobody writes nine fallbacks unless exact
match fails constantly, and our model is smaller than the ones it was tuned
against.

Sorting those nine by one question — can this relaxation select text the model
did not quote? — splits them cleanly. Forgiving indentation or per-line
whitespace preserves every token. Anchoring on the first and last line and
accepting a middle at ≥0.65 Levenshtein does not, and upstream #2433 reports
exactly what that produces: duplicate closing braces, syntax errors, and a
cascade the tool then cannot fix. The deeper lesson is #1261 — opencode's
ambiguity check counts *exact* occurrences while its replacers match relaxed
ones, so a relaxed strategy yielding two whitespace-variants passes a check
measuring something else. Two sites disagreeing about what a match is.

Nothing was relaxed. The case for forgiving layout rests on another harness's
model, and this codebase has already paid for assuming a baseline rather than
running one. So `apply_edit` stays exact, and `match_diagnostics` computes what
a layout-only tier *would* have matched — recorded as `edit_match_shadow` on
every miss, with the exact count, the counts under indentation-flexible and
line-trimmed, and which tier would have rescued it. Adopting a tier becomes a
change against a rate read off `events`; the two fuzzy strategies are not
measured at all, because measuring cannot show they are safe.

Taken outright: a no-op edit is now refused as `edit_no_change` instead of
rewriting the file unchanged and spending a round. Declined: `replaceAll`,
because `expect_count` already makes the model assert what it means, and
empty-`old_text`-creates-the-file, because `write_file` exists and a second
path into creation is one more branch to keep covered.

The payload carries counts and lengths, never `old_text` — it is model-authored,
read out of a source file, and can hold a credential. A test puts an AWS key in
the quoted text and asserts it does not reach the event.

785 passed, both lint gates clean; budgets move unit 53 → 58, integration
71 → 72.

## M51 — precise editing, and what a project registration actually buys (2026-08-16)

`edit_file` replaces an exact block of text and refuses an ambiguous match
rather than applying it somewhere the model did not mean. `old_text` must
appear exactly `expect_count` times — multiplicity is not the fault, ambiguity
is, so a model that says how many it expects may change several — and both
`edit_no_match` and `edit_match_not_unique` leave the file byte-identical,
because an edit that half-applied would be worse than one that never ran.

**Registration clears the per-edit park, and buys nothing else.** Every
overwrite parked before, which is unusable for coding: a fifteen-edit task
would need the operator fifteen times. `prepare_write` now returns
`requires_confirmation = False` when the task carries a project — the existing
mechanism used as designed, the same shape as a Phase 9 standing grant clearing
confirmation on an action that already required it, with an operator
registration as the authority source instead of the trust ledger. The test
asserts the "and nothing else" half too: same root, same protected floor.

**One computation, not two.** `intent_hash` is the sha256 of the bytes the file
is meant to end up with, which is what crash recovery compares against the file
to decide whether a write landed. For an edit that means computing the result
at prepare time, so `apply_edit` is called by the prepare step and by the
handler and by nothing else. If those disagreed, a reconciled write would
differ from the write that was intended.

`edit_file` also needs no idempotency key of its own, which is worth recording
rather than rediscovering: its precondition is the old text being present, and
its own success removes it, so a retry after an interrupted edit fails closed
instead of double-applying.

**A sweep for readers, not a patch at one site.** Four places decided something
from the literal string `"write_file"` — the prepare step, the dispatch
prior-state loader, the pre-execution target-changed check, and crash
reconciliation. They now share `MUTATING_FILE_TOOLS`, so a fifth reader
inherits the set rather than a fifth string literal. Reconciliation gained the
project root along the way: looking for a project task's file under
`[workspace].root` would have reconciled every one of them as "never happened",
and it now sizes the receipt from the file rather than from an argument
`edit_file` does not carry.

**Gating is durable state, never goal text.** `edit_file` is offered only to a
task bound to an enabled project, and with `[code].enabled = false` it is not
registered at all — off means absent, not merely unoffered. The pre-Phase-13
word match still gates `write_file` for tasks without a project; retiring that
guess remains a separate decision with its own evidence. `POST /task` accepts
`project_id` from an operator token only: the route stays companion-reachable
because creating tasks is what the phone is for, while the one field that binds
a task to a source tree is refused — a distinction the route table alone cannot
express, so the bearer dependency now records which credential class was
presented.

Nothing was removed. 779 passed, both lint gates clean; budgets move unit
45 → 53, integration 60 → 71, security 70 → 71.

## M50 — project registration, and the root a tool call is confined to (2026-08-16)

Phase 13's first code. An operator registers a project root through
`/code/projects`; that row is what authorizes mutation inside the directory,
and it lands disabled so a mistyped path is inert rather than live. A task
created with its `project_id` resolves every file tool against that root
instead of `[workspace].root`. Migration `0023_code_projects.sql`,
`store/code_projects.py`, `cli/code.py`, the operator routes, and `[code]`
shipping `enabled = false` with zero project rows.

Confinement stays one function. `resolve_workspace_path` gained the protected
set rather than acquiring a sibling, because "inside the root" and "not this
subtree" deciding in two places is how a symlink satisfies the first and dodges
the second. The protected floor — `.git`, `docs/specs`, `DECISIONS.md`,
`config.toml`, the database files — denies writes and permits reads: consulting
the spec that governs a coding task is the point of having it in the tree, and
§6.4 binds the same subtrees read-only in the sandbox for the same reason. An
operator may widen the floor; a narrower list is unioned back up to it and an
empty one is refused, because the surface that could switch confinement off is
the only one that ever would.

**A protected denial is now a different word from an escape.** "You left the
project" and "you tried to rewrite the spec that governs you" are different
faults with different fixes, so `path_protected` carries the glob that matched
into the `tool_denied` payload instead of both arriving as `path_denied`.

**One real bug, caught by its own acceptance test.** The policy was threaded
into validation and not into execution: `_run_local` still handed the builtin
`self.workspace`, so a path validated against the project root was then joined
to the workspace and read as missing. The two-site trap, exactly. `execute`
now resolves the policy once and passes the same root to both halves rather
than letting either re-derive it.

Also corrected: the spec said migration 0019 and the tail is 0022, because
`extend-nous` still claimed `0018_initiative.sql`. The migration landed as
0023, the spec's §5 and M50 now say so, and the skill now says to read the
directory instead of trusting the line.

Nothing was removed. 766 passed, both lint gates clean; the security budget
moves 57 → 70 with the 13-test confinement set, which owns the directory's new
invariant 11.

## An expired task no longer strands its pending action (2026-08-16)

Surfaced while clearing Phase 13's M50 entry gate, which requires a green prior
suite. `test_task_properties.py` failed on `planning → commit_plan → dispatch →
force_expire`: the task reached `expired` still holding `pending_action_id`.
Pre-existing and intermittent — hypothesis has to generate that sequence to see
it — and now cached, so it replays.

`cancel` distinguishes a tool already in the network, which is not killed
because its completion boundary discards the result, from an action waiting
only on confirmation, which never started and is cancelled on the spot.
`force_expire` had neither branch. The second case strands the action: a
terminal task dispatches nothing and no completion boundary is coming, so it
sits `pending` forever, against `tests/store/CLAUDE.md` invariant 5.

The distinction now lives in one function that both exits call rather than
being copied into the second — two sites encoding the same rule is what
produced the bug. Chasing the remaining readers found the spec-governed half:
the completion boundary tested `status == "cancelled"` at two sites, so a tool
returning after its task *expired* stored its receipt and settled `completed`.
Both now go through one predicate, and a late result is discarded whichever way
the task exited. `tests/store/test_tasks.py` gains the deterministic twin of
the existing cancellation test — red first, on the right assertion — because a
fault only a random sequence can reproduce has not been located.

Nothing was removed; 726 passed, both lint gates clean.

## M49 — Phase 13 ratified: Nous may edit code and run sandboxed commands (2026-08-16)

Governance only; no code. Peter directed that Nous be given coding
capabilities, and chose the maximum-authority shape of the three put to him:
write access to a checkout of this repository, and a general shell rather than
edits-only or an operator-registered command catalog. `BUILD_SPEC_PHASE13.md`
carries the normative text, the `DECISIONS.md` entry of the same date is the
ratification, and the §0 entry gate is open by the same direction.

§0.2 names four bullets across three specs and no others: Phase 4 §9's
"arbitrary code-execution tools" **and** Phase 5 §0.2's restatement of it —
both, because amending one leaves the other standing, which makes this the
first spec to amend another spec's amendment — plus Phase 12 §0.1's workspace
boundary and §9's "write access … toward the repository", each narrowed to
strike the repository only. `config.toml`, the database file, and spec
documents keep their prohibition verbatim, now enforced by a per-project
protected glob set rather than by the workspace boundary.

Two stop lines were deliberately left standing, and shaped the design rather
than the other way round. Phase 4 §9's "autonomous egress outside a task
action" survives because the sandbox has no network namespace at all, so no
command can reach a host whether or not it is allowlisted — that is the main
argument for `bwrap` over a plain `subprocess`, and `tools/egress.py` is not
touched. Phase 12 §9's "any path by which model output becomes spec, decision,
… or gate input" survives because `docs/specs/**` and `DECISIONS.md` are in the
default protected set: Nous may write code, never the authority that governs
it.

The sandbox was probed before the spec was written. `bwrap` fails under
Docker's default profiles three times over, each with a different message
needing a different flag — `seccomp=unconfined`, `apparmor=unconfined`,
`systempaths=unconfined` — while `cap_add: SYS_ADMIN` turned out to be
unnecessary. With all three, a `python:3.12-slim` container under
`network_mode: host` gave `NET_BLOCKED`, `SECRETS_HIDDEN`, `WRITE_OK` inside
the project bind and `ESCAPE_WRITE_BLOCKED` outside it. Two flags proved
load-bearing in non-obvious ways and are now pinned in §6.4.1 and in CLAUDE.md's
Traps: `--unshare-all` implies `--unshare-user`, without which no namespace can
be created unprivileged, and on a merged-`/usr` image `--ro-bind /bin /bin`
shadows the symlink so `/bin/sh` disappears — a failure that reads as a
permissions fault and is not one.

Two costs are recorded rather than mitigated, in §0.3 and as two `RISKS.md`
rows. The three relaxations weaken the container→host boundary to buy a
sandbox→container boundary; the trade is favourable for the threat this phase
introduces, because the harness process already holds full container authority
under host networking with `/secrets` mounted, but it is worse for a compromise
of the harness process itself. And the system can now edit the tests that prove
its own boundaries — covering `tests/` would make the capability useless for
its main purpose, so the mitigation is procedural and binding: a suite run
reported by a Nous task is not evidence, and §8.1 makes the operator's own run
from the deployment tree against the merge the gate that counts.

Nothing was removed. M50–M54 build the registry and confinement, precise
editing, the sandbox, snapshot/diff/revert, and the adversarial suite, in that
order; the phase lands dormant at `[code].enabled = false` with zero project
rows.

## The chat turn stops re-running calls, and runs independent ones together (2026-08-16)

A turn repeated the same tool call two or three times. Captured at the model
boundary the decisions were byte-identical, so it was never exploration:
structured decisions decode greedily, and round N+1 re-derives round N unless
the prompt moved. Almost nothing moved — only the observation was appended, it
goes *before* the current request, and it is framed as untrusted, so the model
reread its own unanswered question last with output above it that it had no
record of requesting. The agent loop names this exact failure at
`agent/execution.py:155` and carries a guard and an instruction against it; the
chat turn carried neither.

`CONTROL_SCHEMA` became a `oneOf` over the three actions, so `call_tool`
requires its `tool_id` — flat `required: ["action"]` had allowed a decision with
arguments and no tool, captured live, which the loop could only break on. A
repeated `(tool_id, arguments)` is no longer dispatched; it gets an observation
naming what it already has and what it may do instead. Live: three identical
decisions now produce one `tool_started` rather than three.

Independent calls now share a round: `call_tools` takes a list, admits
all-or-nothing, runs only `parallel_safe` tools, and returns observations in
declared order. Live, "what time is it, and separately what is 17.5% of 3200?"
became one decision instead of two. `TOOLS_OFFERED_CLAUSE` was rewritten with
it — it said "exactly one tool per decision", which a capability clause must
never keep saying once the turn can do more. Denials also name what *is*
available, since 11 of 12 all-time denials were for a tool that never existed.

Two attempts to cure the repetition both failed against the live model and were
reverted: recording the turn's own call before the observation, and moving the
observation after the current request so the result rather than the unanswered
question is freshest. The second was measured with an explicit "never repeat a
call whose result is already above" in the window and the model still emitted
three byte-identical `read_file` decisions. Neither earned its keep and the
second moved untrusted content later in the window for nothing, so both are
gone. The repetition is contained by the guard, not cured, and the mechanism is
not established — "the prompt did not move" is now falsified. The one clue left:
a small observation is followed by `respond`, a large one by a repeat.

## Five tool-layer faults found by reading the call record (2026-08-16)

Asked what would make the tools more effective, the answer came from the
production `events` table rather than the source tree: 650 `tool_started` rows
since 2026-07-18. Every fault below had a green test proving the mechanism it
had rather than the outcome it produced, which is why none was visible offline.

`secret_detected` was 48% of all tool failures (28 of 58). `secrets.redact`
tells a hashed CDN asset path apart from a credential and `_scrub` has weighed
them differently since 2026-07-29, but `secrets.check` collapses both into
`high_entropy`, and `drop_redacted_results` was the one caller making a *drop*
decision from `check`. For a provider returning a single result the item drop
empties the list and the whole call fails: `trace_ef0adc97` lost an
`mcp.exa.get_contents` page to one asset URL, killed the evidence path its
criterion cited, and parked the task on `guidance_requested` after two rejected
revisions — while three successful scrapes sat in the same task. Items whose
every hit is the URL-path family are now redacted in place and kept. Anything
credential-family still drops entire; reusing `_scrub` verbatim was written
first and rejected, because its test went green with an AWS-key item *kept*.

`gateway._failure_reason` flattened every builtin's named error to
`execution_error`, so ten reasons written to say what to fix never reached the
model — `read_file` is 0 for 3 all time, and on 2026-08-10 spent all three
rounds of one turn learning nothing. Input faults now surface as
`invalid_input:<reason>` from a closed vocabulary; a reason outside it still
flattens, because that flattening is also what keeps paths and provider bodies
out of a model-visible receipt.

`get_current_time` was the most-called tool in the system (124 calls, p50
0.00 s) and returned what `grounding_block` and `current_instant_block` had
already put in the same prompt, so it was removed from `CHAT_TOOLS` — and
restored hours later, which is the more useful half of the story. Measured
properly, on one production snapshot minutes apart: offered the tool, "what
time is it?" costs 1 tool call and 4.0–5.5 s; without it the model answers by
originating a durable task — 13.7–16.7 s, a worker slot, and one of the
session's originations. The removal shipped on a measurement that counted
`tool_started` alone, which scored that task origination as zero. Count what the
turn costs, not what it calls.

Two smaller ones: the four gateway tool events now carry `task_id`, which the
column always had and which every finding here had to be reconstructed without;
and `read_file` gained `start_line`/`max_lines` with `total_lines` and
`next_start_line`, while `search_files` made `pattern` optional so a file can
be found by name. Both file tools' descriptions were rewritten — the time tools
were rewritten after live failures and the file tools never were, and the file
tools are the ones failing.

Removed: the `secrets.check`-based drop test in `drop_redacted_results`, a
second redaction path beside `_scrub` that could not ask the right question.
Left open and recorded in the build-history entry: the model repeats an
identical tool call two or three times per turn (pre-existing, visible in every
measurement including the baseline, and probably now the largest waste left).

## Marking an interaction wrong now leaves a durable fix list (2026-08-16)

The best evidence about what to repair is produced constantly during ordinary
use and none of it was durable. Phase 9's `corrections` was the nearest thing
and could not serve: `action_id` is FK-locked to `actions`, so a wrong answer
with no tool call had no handle at all; there is no note, so it records that
something was wrong and never what to fix; and it forfeits — a correction
against a grant-backed action suspends that grant and resets its evidence
window (`store/grants.py:135-151`), so filing liberally would have revoked
standing authority as a side effect.

New `feedback` table (`0022_feedback.sql`) and `store/feedback.py`. The target
is polymorphic across turn, action, task, and session, validated in the store
rather than by an FK, and the context columns are derived from the target
rather than reported by the caller. Filing is consequence-free; spending a row
as trust evidence is a separate operator act, `POST /feedback/{id}/escalate`,
which writes the Phase 9 correction, takes the forfeiture, and links the row in
one transaction. That required extracting `record_correction_in_transaction`
from `record_correction` — a behavior-preserving split, since §5.1 makes
correction and forfeiture atomic and a second transaction would have broken
exactly that.

Two surfaces file: `/wrong` in the chat REPL and the task shell, and a
long-press on an assistant bubble or a button on task detail in the app. Both
chat helpers, `_plain_turn` and `_streamed_turn`, now return the whole turn
rather than its prose, because only one of them carrying `turn_id` would have
made flagging work in a terminal and silently not in a pipe. Reading is
operator-only: `harness.cli.feedback list` and an `export` that renders the
rows as markdown.

The note is human free text reaching durable storage, so it passes the secret
detector at the API boundary, and the audit event carries ids and the category
but never the note. Feedback reaches no model context, no memory, and no tool;
a test asserts the byte-level absence rather than leaving it to construction.

`BUILD_SPEC_MOBILE.md` §5.1 gained one row, `POST /feedback`, recorded as the
sixth §0.2 amendment; `GET /feedback`, resolve, and escalate are named in the
"everything else" row so the exclusion is written rather than inferred.

Regressions failed red first: splitting the insert from its audit event made
the atomicity test fail on the orphaned row, and the fix restored it. Full
offline gate: 699 passed with 10 live tests deselected; repository-wide Ruff
lint and format checks are clean. The app is 110 tests green with `tsc` and
`eslint` clean. Verified against a live instance on a scratch database: the
CLI filed, listed, exported, and resolved; escalating a turn refused with the
reason; a companion token filed (200) and was refused the fix list, the
resolve, and the escalate with a 404 byte-identical to a nonexistent route.
Not yet done: the production redeploy, and the device ceremony the app half
still owes alongside MB5 and MB8. Evidence:
`build_history/interfaces/FEEDBACK_FIX_LIST_2026-08-16.md`.

## Gmail reservation discovery finds the two Inbox confirmations (2026-08-15)

`task_97cd66b9` searched `restaurant reservation newer_than:14d`. Gmail reads
adjacent bare terms as literal AND, so that was a narrow text query masquerading
as semantic discovery. A second, independent defect made successful listings
incomplete: the generic secret boundary dropped a whole message row when one
known metadata field—or merely that field's JSON wrapper—crossed the entropy
threshold. Finally, a full 50-row prefix could be mistaken for complete
coverage.

Those three boundaries were repaired, but the operator's Can Solé
discriminator exposed the remaining one. A metadata-only, operator-authorized
search across Inbox categories returned both expected messages: Can Solé and
Can Vallés are `CATEGORY_UPDATES`, not `CATEGORY_PERSONAL`. The 2026-08-07
Primary-only filter had made them unreachable despite their appearing in the
Inbox.

`list_messages` now has a strict `include_updates` boolean, false by default
and rejected without a query. Opting in removes only the Updates exclusion;
Promotions, Social, Forums, spam, and trash remain provider-excluded. The
catalog gives reservation discovery the exact multilingual OR query
`(reservation OR reserva OR booking) newer_than:14d`, limit 50, and the exact
`after:/before:` syntax for any truncated split. The generic execution contract
still forbids an absence claim from a prefix. For Gmail's exact body-free
six-field listing only, unsafe fields remain redacted in place with
`redacted_fields`; unknown shapes remain whole-row fail-closed. Snippets still
require a separately confirmed `get_message`.

The regressions failed red for literal-query guidance, raw-field loss,
label-field loss, JSON-wrapper-only loss, truncated-prefix absence, the missing
Updates opt-in, non-boolean and unbounded opt-ins, and incomplete multilingual
query/split guidance. The full offline gate is 692 passed with 10 live tests
deselected; repository-wide Ruff lint and format checks are clean. A final
WAL-safe 43,241,472-byte backup was mirrored before deployment, and Gmail
`list_messages` was re-acked at
`a7b3dafadc1243f8e6dd2be6f4150c927e0a035ca46e479afa68b9dd2e311f20`.

Live read-only proof retained all 50 of 50 Primary rows with zero dropped
results, then isolated the category issue. Controlled task `task_2edbda2f`
returned 14 untruncated multilingual matches including both restaurants.
Natural-language task `task_ce2c20d7` independently chose
`include_updates:true` and the exact OR query, made one Gmail call, and reported
exactly Can Solé and Can Vallés while rejecting cinema bookings, interviews,
and newsletters. No message detail, Calendar call, label change, send, delete,
or other external write occurred. Evidence:
`build_history/maintenance/GMAIL_RESERVATION_DISCOVERY_REPAIR_2026-08-15.md`.

## An empty conditional is a result again, not an unexplained failure (2026-08-15)

`task_2d7b26ec` did not have a tool failure: all three Gmail actions completed.
It found no qualifying reservation among the two messages it inspected, then
returned a bare `fail` instead of revising away the inapplicable calendar step.
The decision validator supplied `the model reported failure without a stated
reason` and terminalized the task with zero failures and zero revisions. That
placeholder was a workaround for an older unactionable `fail_message`
rejection, but it also turned a recoverable empty branch into an unexplained
task failure.

The existing mechanism is repaired at its boundary. The execution contract now
states that terminal `fail` needs a reason and that an empty candidate set or
false conditional is a result that revises remaining effects into one no-tool
asserted report. Missing or blank reasons consume the existing one bounded
decision repair, whose guidance names both legal alternatives; explained
failures remain legal. The prior empty-candidate integration test was
strengthened to reproduce the bare failure, assert the repair prompt, revise,
and complete. It failed red because the task terminalized before the scripted
revision. The genuine dead-evidence control still fails with its stated reason.

Full offline gate: 691 passed, 10 live tests deselected; scoped Ruff lint and
format clean. After a WAL-safe 43,241,472-byte mirrored backup, Nous was rebuilt
and restarted. Live read-only probe `task_bdb98d3b` returned zero results for a
unique Gmail subject, revised the conditional `get_message` step into a no-tool
report, and completed with one search call, one revision, and no second tool
dispatch. Final health is green: worker alive, crash count 0, queue empty, last
LLM call successful, WAL 0 bytes. Evidence:
`build_history/maintenance/EMPTY_CONDITIONAL_FAIL_REPAIR_2026-08-15.md`.

## The last actionable extraction and the revision that erased its own repair are cleared (2026-08-15)

The remaining actionable dead row was not a new outage: `job_a77082ad`, an
`extract` created on 2026-08-06, had spent both attempts on the same transient
llama.cpp `503` window. The retry-spacing repair made that impossible for
`agent_step`, but the ordinary-handler branch still called `jobs.fail` without
the worker's configured backoff. The same omission was visible twice on
2026-08-15: each extraction spent four attempts in roughly 40 ms. The generic
branch now passes `retry_backoff_s` too, and the worker-race test executes a
failing real queue job and proves it receives `run_after` and cannot be claimed
again immediately; it no longer merely checks that the setting reached a
worker attribute.

The restaurant-reservation task exposed a second deterministic fault behind
`P5_REVISION_PROGRESS`. The planner was already told exactly what to do when a
conditional branch proved empty — preserve completed work and add one no-tool
asserted reporting step — but `_compact_terminal_assertions` deleted that shape
before validation. Rejected raw plans are not stored, so the audit cannot prove
whether the production model returned the reporting step or omitted it; the
recovery contract was broken regardless, because a model that followed the
instruction was deterministically turned into the same completed-only plan.
The next production attempt restored the unchanged plan and parked on
`P5_REVISION_CHANGES_NOTHING`. Terminal presentation stages are still removed
normally, but the compactor now preserves one when all preceding steps are
verified identities from the prior plan, because then it is the revision's
only remaining work. The production sequence is reproduced end to end with a
real store, planner, gateway, and scripted model; only the listing call runs,
the no-match step survives publication, and the task completes.

Full offline gate: 691 passed, 10 live tests deselected; repository-wide ruff
check and format clean. A WAL-safe 43,241,472-byte backup was mirrored to the
second disk, restored with `integrity_check: ok`, and initialized against the
current migration set at schema version 21 before deployment. After rebuilding
and restarting Nous, `job_a77082ad` was requeued and completed on attempt 1.
Docker and `/health` now report healthy: worker alive, crash count 0, queue
empty, two historical terminal `agent_step` rows still visible, and
`dead_actionable=0`. No prompt text, schema, migration, configuration, or spec
contract changed. Evidence:
`build_history/maintenance/CONDITIONAL_REVISION_AND_JOB_BACKOFF_REPAIR_2026-08-15.md`.

## The origination cap stops being a lifetime quota (2026-08-15)

Reported from the phone as "a task limit of 3", which it was — but not the
limit anyone intended. `tasks.count_for_session` counted every row the session
had ever created, terminal ones included, so the three originations were spent
permanently and no amount of waiting returned them. The refusal said "wait for
that work to finish", which was never once true.

`count_in_flight_for_session` now excludes `TERMINAL_STATUSES`, and the refusal
reports what is actually running. Nothing was added to keep the old counting
alive — no flag, no second path — and the value stays 3, because with the
counter fixed the number is a concurrency ceiling and 3 is a reasonable one.

Red before green in both halves, in the test that already owned this invariant
(`test_origination_is_bounded_per_conversation`): the wording assertion failed
first, then the settlement assertion failed on its own after the message was
corrected, proving the counter and not just the prose. The bound itself is
unchanged and still proven by the same test — the three in-flight tasks it
creates are all non-terminal, so the injection-loop property never depended on
counting settled work. Full suite 690 passed, ruff clean.

**Deployed and measured the same day.** Across all 112 sessions holding tasks,
eight were sitting at the cap with nothing actually running — one of them
having accumulated eight tasks — and every one of them is free again. No
session on this deployment has a task in flight, so the cap is currently
binding on nothing, which is the right state for an idle queue and is not what
the old counter reported. Evidence in
`build_history/chat/verification/LIVE_ORIGINATION_CAP_2026-08-15.md`.

The harness reads `degraded` before and after, from three dead jobs dated
2026-08-06 that this change neither caused nor touches.

## MB8: the 48 seconds are narrated now, harness and CLI (2026-08-15)

Ratified this morning, built this afternoon. `POST /chat` negotiates on
`Accept`: `text/event-stream` gets frames, everything else is byte-identical to
before. No new route, so §5.1's scope table and `COMPANION_ROUTES` are
untouched, and there is still exactly one `commit_turn` call site — `_run_turn`
was lifted to module scope and both deliveries call it with an emitter that is a
no-op on the JSON path.

The reason this was deferred for months is the first test in the file: a reply
must be visible to a client if and only if it is durable. With `commit_turn`
patched to raise, the streamed body carries no `turn` frame, no fragment of the
reply, and the transcript stays empty — the terminal frame is `error` with
status 409.

**The idle-gate hazard §4.3 predicted is real, and I nearly concluded the
opposite.** A first probe seemed to show the old middleware holding the gate
correctly; it was gating `FakeLLM.chat` while a non-smalltalk turn answers
through `chat_structured`, so the turn had finished before the sample. With both
entry points gated the red/green is unambiguous, and the middleware now wraps
`response.body_iterator` so accounting spans the generator. An unreproducible
hazard and a badly instrumented test look identical from outside, which is the
part worth remembering.

Live through the path the phone uses — `tailscale serve` → `…ts.net/nous` — a
weather turn emitted `accepted`, ten `task` frames tracking
queued → planning → running → waiting_for_tool across both plan steps with their
descriptions, then `completed`, then one terminal `turn` at 48s. (The first
such run emitted eleven, one of them a second `queued` that said nothing new:
the goal rode the first frame and was being compared along with it, so dropping
it made frame two differ. The goal is now compared out.) The CLI, driven
through a real pty, rewrites one progress line with `\r` and erases it, leaving
the scrollback holding only `you>` and `assistant>`; piped, it is unchanged.
Evidence in `build_history/mobile/verification/MB8_HARNESS_VERIFICATION_2026-08-15.md`.

The app half landed the same day (`nous-mobile` 5a22622) — `chatStreamed` beside
`chat`, the progress line under the composer, and the collapsed
`took 33s · 2 steps · 3 tools` summary tapping through to the task screen that
already exists. 108 app tests green. **No device build has ever been verified in
that repository**, so `expo/fetch`'s streaming body is confirmed in the tree and
nowhere else; §11 Q3's hardware spike is owed before that half is green.

## The prompt cache is not a latency lever, and the health signal caught its own bug (2026-08-15)

`llama-server` holds 8.3 GiB resident and 6.3 GiB swapped on a 15 GiB box, with
the ~8 GiB prompt cache its largest swappable allocation, so I expected a
*smaller* cache to be faster — fewer entries, but resident ones instead of
paging from disk. Two arms, same three goals twice each, both from a cold
`llama-gen`. **Wrong.** Prefill costs 0.945 ms per token re-read at 8192 MiB and
0.928 ms at 4096 — identical, so a swapped-out cache is not measurably slower to
restore and the premise fails. The whole difference is reuse: 59.5% against
55.7%, 23,820 more tokens re-read, 173.8s against 192.8s total. 4096 buys 3.5
GiB of RSS back for ~16% more prefill, which is a real trade for a cramped box
but not a speed win. Reverted to the 8192 default and recorded so it is not
retried from theory.

Restarting `llama-gen` for that experiment then killed two `extract` jobs
mid-flight, and **the health repair from earlier today reported `ok` when it
should not have.** Their tasks had completed, so the terminal-task exemption
excused them — while two turns' memories had silently gone unwritten. Requeuing
a dead `extract` still does the extraction; requeuing an `agent_step` for a
closed task does nothing. The exemption is now `agent_step` only, every other
kind counts regardless of task status, and the corrected signal immediately read
`degraded / dead_actionable 3`. Both jobs were requeued and ran. One actionable
row remains — a 2026-08-06 `extract` for an expired task — left deliberately for
an operator judgment rather than cleared, which is the whole point of a signal
that discriminates.

## Probing the planning change found three older faults, and all three are fixed (2026-08-15)

Eight live goals were run to prove the planning change below did not make plans
worse. Two of them failed, neither because of it, and chasing both to their
causes was worth more than the change that surfaced them.

**"List the files in my workspace" did not work, and had not since at least
2026-07-20.** `list_directory` was denied `path_denied` on identical arguments
three times and died on `max_consecutive_failures` having called no tool at all.
The denial payload was `{"reason": "path_denied", "tool_id": "list_directory"}`
and nothing else, so the only move the model had was the one already refused —
the failure class this repo has now recorded four times. The branch three lines
above it in `tool_admission` has carried the legal alternative since 2026-07-29,
with a comment explaining exactly why; the argument branch beneath it was never
given one. It has one now, and only the *rule* travels, never a value. The goal
completes in 14.5s: the denial still fires once, and the model corrects on the
next decision instead of repeating itself to death.

**A step that both searches and fetches could become uncompletable.**
`augment_fetch_steps` gives such a step several interchangeable backends with
different receipt envelopes, and `_normalize_content_fetch_criteria` — written
for precisely that — was skipped whenever the step also declared a search tool.
27 such steps since 2026-07-27; one parked a task today. Normalization now fires
whenever a step holds more than one content-fetch backend, and works per
criterion rather than per step, so a mixed step's *search* criterion survives
intact: collapsing that one too would let the step complete without ever
verifying a URL was found. Search and fetch are not separable by path shape, so
the discriminator is receipt history. The goal completes in 31.1s with
`[latest.output.body.results.0.title, latest.output, latest.ok]` — search
preserved, fetch collapsed to the common boundary.

**`/health` had stopped being able to tell the operator anything.** `degraded`
was `dead > 0`, the queue's only remedy was `requeue`, and all three dead rows
belonged to tasks already `expired` or `failed` — so the light could not be
turned off and had been on for 159 consecutive container checks. A dead job
whose task is closed can accomplish nothing and no longer counts; everything
else still does, including a dead job naming no task, because the default is
that a dead job needs a human. **Added:** `jobs discard`, the counterpart to
`requeue` that the queue never had. `/health` reports `ok` again, with `dead=3`
still in the report so the rows stay visible rather than hidden by the fix.

## A weather answer took 48 seconds, and 4,504 tokens of it described tools the plan could not call (2026-08-15)

The operator asked why. `task_aa4f446e` measured 47.55s: 26.07s of it was
prefill — more than decoding, tool calls, retrieval, SQLite and the job queue
combined — 13.20s decode, 4.09s waiting on the internet, 4.19s harness. Eight
model calls read 27,824 prompt tokens to emit 853. The largest single item was
the planning call at 15.11s, a 13,393-token prompt with no cache reuse at all,
and 4,504 tokens of that prompt were JSON input signatures for all 34 tools
authorized to the goal. The plan named three.

**Removed:** the `[TOOL SCHEMAS]` content of the planning call — one line,
`agent/plan.py` now passes `tool_schemas=[]`. Planning proposes a plan; it calls
nothing and writes no arguments, so a signature describes an operation that call
cannot perform. Empty rather than absent: the first shape omitted the block and
was withdrawn on reading §6.2, whose verbatim contract references the list ("an
empty TOOL SCHEMAS list only means the current step may not call a tool") and
would have been left pointing at nothing. §6.3's allowlist MUST is untouched —
identity still reaches the planner through the capability catalog and the
instruction's tool-ID line, and `P1_TOOL_ALLOWED` and the gateway enforce it
independently of any prompt. Cold-to-cold on the deployment: 13,393 → 6,490
tokens processed, 15.11s → 9.68s, of which ~3.8s is this change.

Probed live over eight real goals across two deploys, because the fake LLM
cannot answer whether a planner still names tools well: correct tool identities
in every one, and the weather goal reproduced its pre-change plan shape exactly.
Two probe failures were chased to pre-existing causes and left unrepaired —
`path_denied` on `list_directory` burning three strikes (also 2026-08-01 and
2026-07-20), and a `P5_REVISION_CHANGES_NOTHING` park on a step mixing a search
tool with its fetch fallbacks (that shape appears 27 times since 2026-07-27,
twice on 2026-08-15 before the deploy).

**Three sibling levers were proposed and not taken, two of them mine to
withdraw.** Removing the `complete_step` model round-trip would have saved 8.4s
of the 47.55s and was wrong: `build_decision_instruction`'s `active_step_ready`
branch asks whether an observation is *semantically* sufficient, which
`evaluate_criteria` cannot, and this very task is the counterexample — exa
satisfied both of step 2's criteria mechanically while returning Weather
Underground navigation chrome, and the model rejected it and called firecrawl
instead. Auto-completion would have finished on nav chrome. Speculative decoding
was proposed before reading `run-llm.sh` and is already in force since
2026-08-01 (0.68 draft acceptance observed on the plan call). Prompt-cache
tuning is now diagnosed precisely — the cache runs at its 8192 MiB ceiling with
67 evictions in a day, and 23 of 204 requests were fully cold at a cost of
50.2s — but the remedy is blocked: the host is 13 GiB into swap on 15 GiB of
RAM, so `--cache-ram` cannot go up. Evidence in
`build_history/phase3/verification/PLANNING_TOOL_SCHEMAS_VERIFICATION_2026-08-15.md`.

## The harness was re-measured against Qwen3.8-27B, and needed nothing (2026-08-14)

The operator swapped the generation model to Qwen3.8-27B earlier today, at the
deployment layer only. Everything the harness believed about 3.6 was checked
live rather than reasoned about, because none of it is offline-provable. The
`json_schema` grammar is in force — a schema admitting one document returns it
in 16 tokens, which is the check that would have caught the 2026-08-10 outage.
Thinking is still off, so `reasoning_headroom_tokens = 0` is still right. Cold
start is ~30s against 32s, so the `[jobs]` 56s retry span still outlasts one.
And `/apply-template` now renders all three of three system messages instead of
silently discarding the third, which means `context/assemble.py`'s
single-system-message invariant is no longer load-bearing on this model — it is
kept unchanged anyway, because it costs nothing and relaxing it would re-open
the retrieved-memory-invisible defect against any rollback.

All four chat probes pass, including the fourth, which needs a session whose
task has completed: one was seeded by hand (`sess_bcdd3680` / `task_f59d56ad`,
the Lisbon weather goal) and the probe run against it. That task settled in 57s
across 3 actions, outside `[chat] inline_task_wait_s = 45`, so the turn gave the
proven "still running, ask again" fallback — inside the 18–64s range measured on
3.6, and one sample, so nothing moved.

**Nothing was built.** Two candidate changes were measured and rejected on the
measurement, and both would have added a second control path over something
already owned elsewhere. Per-request `reasoning_effort` — 3.8's one genuinely
new capability — spends the entire 900-token plan cap on reasoning at every
effort level and returns no document; given 4096 tokens of headroom, `low`
planned worse than no thinking at all and `medium` matched the baseline for 4.2x
the latency. A `[llm]` sampling section was rejected because structured calls are
greedy and provably unaffected (five byte-identical runs of the real plan call),
and the plain path measured clean at the new 0.4/0.9. Recorded but not repaired:
the relevance judge is a generation call, its original label set is gone from
disk, and a rebuilt precision-sensitive set scored 10/12 with zero false
admissions and two missed relational facts on social questions — with no 3.6
baseline, the direction is unknown. Three comments asserting 3.6 measurements as
current fact were corrected in `config.toml`, `harness/config.py`, and
`harness/context/assemble.py`; the full evidence is in
`build_history/operations/MODEL_SWAP_QWEN38_2026-08-14.md`.

## Registered validator calls are now executable before a plan can commit (2026-08-14)

Repaired the completion loop exposed by live task `task_5cb59381`. Both
`next_occurrence` actions returned the requested
`2026-08-21T13:00:00-04:00`, but the plan had committed
`observation_equals(target, latest.output.iso8601, ...)`: `target` was treated
as an action ID, the receipt-relative path incorrectly repeated `latest`, and
the correct receipts therefore read as `observation not found`. Two successful
calls, two identical completion refusals, and two unchanged rejected revisions
left the appointment task parked without dispatching the calendar update.

Plan commit now validates every registered call's arity and, for receipt
validators, the target and receipt-relative path. An invalid call is rejected
as `P2_VALIDATOR_CALL` before any plan or action commits, and its retry detail
shows the executable form. The planner now distinguishes observational
`latest.output.*` evidence from deterministic `output.*` validator paths with
a concrete example. Explicit durable `action_<8 hex>` targets remain valid, as
Phase 3 permits. The production incident was captured in the existing
parameterized plan-rejection invariant and made red before the repair; the
validator and agent-flow scope passes 46 tests. A real-model planning probe
with core memory, retrieved memory, prior receipt shapes, and the current-time
block then produced the executable form on its first call for both timestamp
and weekday equality; the three deployed chat prompt probes also passed (the
session-dependent fourth skipped by design). Rebuilt and restarted the scoped
`nous` service from this tree; deployed source hashes match, startup is clean,
and the worker is alive with empty running/queued counts. `/health` remains
degraded only for the three pre-existing dead jobs from August 1/6, not this
repair. Startup reconciliation expired the original task because its deadline
had already passed; its only actions remain the two completed
`next_occurrence` reads, with no calendar update dispatched.

**Removed:** name-only acceptance of registered-but-unexecutable validator
calls. No validator, action-ID lookup, or equality gate was removed.

## Nous can read PDFs, through a contained third-party MCP server (2026-08-12)

Operator direction was "install docling and integrate it as a tool for reading
PDFs". The library-plus-builtin shape was rejected before any code: docling's
PDF pipeline needs `docling-ibm-models`, and with it torch, torchvision, and
transformers — ~1.6 GB of new import surface inside the process holding the
database, the egress gateway, and the secret detector, for one file format.
Attached instead as the seventh MCP server, which costs the harness no
dependency at all, and the first one this repository did not write.

`servers/docling_stdio.py` is what made that acceptable. `docling-mcp`'s
shipped defaults are wrong here in an expensive way — conversion mode defaults
to REMOTE, which uploads every document, *including local files*, to a
`docling-serve` endpoint, and a cache miss downloads weights from
huggingface.co. Both are environment variables, which means both would
otherwise be typed once into an `mcp add --env` line and never looked at again.
The launcher is now the only way this server starts: it replaces the
environment rather than extending it, forces local mode with a blanked service
URL, sets `HF_HUB_OFFLINE=1` against read-only bundle-local weights, loads only
the `conversion` and `manipulation` tool groups, and refuses to start when a
weight is missing instead of reaching for it. Five tests in
`tests/security/test_docling_launcher.py` pin each of those, and each was made
to fail on demand before it was kept.

Verified against the real image with the real MCP client, not a fake session: a
12-page PDF converts in 25.6 s fully offline, and the anchor tools read its
headings and body back. Two build defects surfaced there and were fixed in the
bundle rather than in the harness image — `opencv-python` swapped for
`opencv-python-headless` (a slim image has no `libxcb`) and
`TORCHDYNAMO_DISABLE=1` (no C++ compiler). The 25.6 s is also why the ceremony
sets a 300 s policy timeout: `[mcp].default_timeout_s` is 30, which would have
failed every real document. The offline suite caught a defect in this work
too — the new tests wiped the process environment and broke
`test_import_confinement` several files later, which reads like a conftest
regression and was not one.

**Removed: nothing.** No config section was added either; `[mcp]` already
governs this and a `[docling]` switch would only be a second place to look.

The bundle is built by `deploy/docling-mcp/build.sh` into `/opt/docling-mcp`
and mounted read-only — not baked into the image, not in the harness venv.
**Attached live** as `mcpsrv_2d5de792`: eight tools discovered and snapshotted,
all at the deny-biased default, the one policy row being the 300 s timeout, and
a workspace PDF converted in 25.8 s in the deployed container. The ceremony
itself taught two things now written into `deploy/docling-mcp/README.md`:
`mcp test` cannot precede `mcp enable`, because both share the connect path and
spec-building refuses a row that is not yet enabled — a 502 that looks exactly
like a broken binary — and `--arg=--bundle` needs the `=` spelling or argparse
reads it as a missing value. What remains is a first confirmed call driven by a
real task through the gateway; everything verified so far spawns the stored row
directly, which proves the server and the launcher but not `_admit`, the
confirmation gate, or the receipt envelope.

**Then the `source` parameter was closed**, prompted by the question "is there
a way to use docling without providing an external URL?". Both of its branches
were unbounded: a URL is fetched by docling outside `harness/tools/egress.py`,
and an absolute path is read outside the jail `read_file` sits in, because an
MCP schema carries no `workspace_path` format for the gateway to act on —
`/secrets` is mounted in this container and docling parses text perfectly well,
which made the second branch the sharper one. A measurement decided the fix: a
full conversion with layout, tables, and OCR completes with every outbound
connect denied and none attempted, so `deny_egress` bans them outright and
`confine_sources` refuses a URL, an outside path, and a traversal in ~50 ms.
Network-namespace isolation was rejected — `unshare -n` is denied in the
container and enabling it would mean granting `CAP_SYS_ADMIN` to reduce reach.
The launcher also rewrites the two conversion descriptions, because
`_failure_reason` collapses every MCP failure to a flat `mcp_error` and a
refusal therefore teaches the planner nothing; the description is the only
channel left, at the honest cost that changing one revokes relaxed policies
until the next connect. One residual is
narrowed rather than gone: the guards are Python-level, so they hold against a
wrong argument and a buggy dependency, not against hostile code running inside
the bundle, and they patch dependency internals that a rebuild must re-verify.

## The first standing-grant clock is running (2026-08-12)

Phase 9 has been enabled and empty since 2026-08-05 — the ledger reported zero
eligible pairs across 76, so `POST /grants` refused every request that could be
made. The cause was never the machinery: production arguments are near-unique
per call, and the ledger groups by byte-exact argument identity
(`grants/ledger.py:79-82`) with no default injection anywhere in the path
(`tools/registry.py:299`), so almost nothing accumulates a streak.

Reading `mcp_tool_policies` against the live database narrowed the candidate set
to one. The ledger counts only confirmation-gated, operator-confirmed,
completed actions (`ledger.py:48-58`), and every read tool on this deployment
has been de-gated to `not_required` — exa, cloudflare, firecrawl,
`gcal.list_events`, all of nous-status. What remains is `mcp.gmail.list_messages`
(always-confirmed, snapshot acked), which is also the mailbox watcher the
2026-08-07 initiative work was enabled for.

Shipped: `template_c16e79b3` (`gmail-unread-watch`, bound to
`parked_action_reminder`, `max_tool_calls=1` so a task cannot emit a second
differently shaped dispatch) and `schedule_bf1edd0b`, `0 12,17,22 * * *` UTC —
three fires a day in the operator's daytime, exactly the ratified class budget.
The pair is `{"query": "is:unread newer_than:1d", "max_results": 10}`, digest
`69b7967…`. The trick that makes it accumulate is putting the time-dependence in
Gmail's relative `newer_than` operator rather than in the arguments: the string
never changes while the window it selects slides. Absolute timestamps are what
made `mcp.gcal.list_events` produce 15 shapes from 15 confirmed executions.

Verified live before committing to the cadence. A one-shot probe schedule fired
at 09:05Z; `task_e4bfcb39` dispatched `action_9ddf37f9` with
`{"max_results":10,"query":"is:unread newer_than:1d"}` — digest identical to the
designed one, so the goal template does pin the arguments through the model —
and parked for confirmation. Two by-products: `message_41d75eeb` is the first
`parked_action_reminder` composed from a `waiting_for_user` task, the branch
M45's live verification explicitly could not prove, and it carried
`hold_reason: quiet_hours` at 05:05 local, which is why the ratified cadence
fires in daylight — a held reminder is no push, and no push is no confirmation
inside the one-hour scheduled-task deadline.

Three fires a day for fifteen days is 45 clean over ~14.4 days; simulated
against the real modules, that turns the pair eligible and `granting.create`
issues the grant. Nothing is granted yet and nothing can be before ~2026-08-27,
and `RISKS.md` still binds the M34 re-ratification to land *before* the first
grant. The cost is the honest one: roughly 45 operator confirmations to stop
confirming that one shape. Full reasoning, failure modes, and the day-1 check
are in `build_history/phase9/planning/GRANT_CANDIDATE_PAIR_2026-08-12.md`.

## Muse-Glimmer measured against Qwen3.6, and reverted (2026-08-10)

Muse was made to work first — the paragraph below records the llama.cpp patch
that got constrained output out of it — and then measured against the model it
replaced. Same goal, same 5 steps and 2 tool calls: **5m04s on Muse against 42s
on Qwen3.6**. The cause is structural, not tuning: that task was ~15 model calls
of ~700 generated tokens each, nearly all reasoning, at 38–59 tok/s with draft
acceptance 0.376 — the GPU was never the constraint. It also expired
`[chat] inline_task_wait_s` on every chat-originated task and answered a
greeting with `start_task`.

`reasoning_strength=low` was measured as the fix and works — 13.4s against 52.7s
on the real plan prompt, 511 tokens against 2633, identical plan — but the
operator chose Qwen, which is faster again with no reasoning cost. Qwen3.6 is
restored and verified: `task_0c0ced03`, the same weather goal, completed in 42s.
`reasoning_headroom_tokens` is back to 0. `llama-muse.service` and the llama.cpp
patch are kept but disabled, so revisiting is three steps; the measurements and
the switch-back procedure are in
`build_history/operations/MODEL_EVALUATION_MUSE_2026-08-10.md`.

## Muse-Glimmer ran the harness, on a patched llama.cpp (2026-08-10)

Operator direction after the morning's outage: use the Muse model. The blocker
was in llama.cpp, not in configuration — b10356 routes this template to a
dedicated handler that builds a grammar only when *tools* are offered and never
reads `inputs.json_schema`, so Nous, which sends a schema and no tools, got no
constraint at all.

The cheap fix was tried first and rejected on evidence. `--chat-template chatml`
restores grammars and makes structured calls cheap — a valid plan in 246 tokens
with no reasoning — but prompted outside its native format the model writes its
own channel markup into plain replies: `to=self<|message|>` followed by raw
chain-of-thought. Chat turns end in a plain call, so that was disqualifying.

What shipped is a 15-line port of `response_format` support from the GPT-OSS
handler, which is the same shape of channel format, kept as a patch file in
`deploy/patches/` for re-application after any llama.cpp update. Only the final
`to=user` message is constrained, so reasoning still happens on `to=self` turns
and arrives separated in `reasoning_content`. `reasoning_headroom_tokens` — built
earlier the same day — carries the thinking cost at 4096. The server is now
`llama-muse.service`, which `Conflicts=` with `llama-gen.service` since both bind
:11235 and want the whole GPU; the Qwen unit is disabled but intact for rollback.

Verified live: `task_941c51a4`, the weather goal, completed across 5 steps and
2 tool calls with no failures or revisions. Offline suite 662 passed. Two costs
are real and recorded in DECISIONS.md: the same goal took 5m04s against Qwen's
41s, which makes `[chat] inline_task_wait_s = 45` almost always fall back; and
the model answered "Hey Nous, good afternoon!" with `start_task`, spawning a
task that made an external call before being cancelled by hand.

## Structured output survives a model it was not configured for (2026-08-10)

Reported from use: *"Nous just failed."* `task_60e1b620` died in planning with
two `P0_STRUCTURED_OUTPUT` rejections and zero revisions. The cause was not in
the harness: `llama-gen.service` had exited at 18:07 UTC and a hand-started
`llama-server` serving Muse-Glimmer-30B took port 11235 seven seconds later,
launched by a different Claude Code session and recorded nowhere. `[llm]
base_url` names only the port, so the harness followed it.

Two faults compounded. The server silently dropped the JSON-schema grammar —
`"grammar":""` in its slot parameters where Qwen's held a full grammar — so a
schema admitting exactly one document returned the prose "The capital of France
is Paris.", and structured calls conformed only by luck. Separately, the manual
command omitted `--chat-template-kwargs '{"enable_thinking": false}'`, and a
thinking model bills reasoning to the same `max_tokens` as the answer: replaying
the real plan prompt, the deployed 900-token cap went entirely to reasoning and
returned empty content, first succeeding at 4000. The plan document itself is
~165 tokens, so the cap was never the constraint on content.

`llama-gen.service` was restored and the same probe now returns the one
permitted document in 22 tokens. Two repairs shipped with it. `plan.py` caught
`TruncatedOutputError` under the broader `except StructuredOutputError` and so
recorded every truncation as a schema failure — `graph.py:598` had made that
distinction for the decision loop since it was written, the planner never did —
which pointed the diagnosis at the planner while the schema was never reached;
it now records `P0_OUTPUT_TRUNCATED` with the cap in the payload. And
`reasoning_headroom_tokens` gives a thinking model room *on top of* each output
budget rather than out of it, at the one boundary every structured call passes
through. It is deliberately not a widening of the existing budgets:
`max_output_tokens_plan` is also the `P4_TOKEN_BUDGET` limit on how long a plan
may be, so spending it on thinking would have licensed longer plans as a side
effect. Deployed at 0 — Qwen runs with thinking disabled — with 4096 recorded
as the measured starting point should one be served here again. Nothing was
removed.

Verified live: `task_a9f3c345`, the same weather goal, planned and completed in
41 seconds across 4 steps and 2 tool calls. Offline suite 662 passed. Two
findings left open and written up in
`build_history/operations/STRUCTURED_OUTPUT_OUTAGE_2026-08-10.md`: the live
embedding-stability ceremony fails under CPU contention (7.9e-05 against a 1e-6
tolerance; bit-identical at rest), and three dead jobs from 2026-08-06 still
hold `/health` at `degraded`.

## A chat turn waits for the task it started (2026-08-10)

Reported from use: *"the chat is still saying it starts a task instead of just
running it."* The sentence was not the model's — `originate()` returned it
literally and `generate_response` returned that without a second model call, so
no wording change could have touched it. The asynchronous shape followed from
the idle gate: `/chat` counts as an active chat for its whole life
(`api/app.py:174`) and the worker claims an `agent_step` job only when none is
active (`jobs/worker.py:54`), so a turn that waited on the worker waited on
itself. Meanwhile the answer usually existed within the minute the operator was
already sitting there — chat-originated tasks measured 18–64 s on this
deployment.

The turn now releases the gate and polls for up to `[chat].inline_task_wait_s`
(0 by default, 45 s deployed), then hands the settled task to the model as an
untrusted observation and lets it phrase the answer. It does not drive the
iterations itself: the worker's `agent_step` branch owns schedule and
initiative surfacing, job failure, and dead-job cleanup, and a second driver
would have copied and drifted from all of it. Nothing was removed; the
pre-wait sentence remains as the deadline fallback.

Two live probes caught two defects before this settled. `AUTO_TASK_CLAUSE`
still opened "you cannot search, fetch, or act on the outside world inside this
turn", which stops being true the moment the observation returns — production
reported the forecast its own task had fetched, prefaced with "I cannot check
live weather data directly. However, based on the retrieved context…". And the
wait's "still advancing" allowlist omitted `waiting_for_tool`, the status a
task holds for the length of every external call, so the wait broke mid-search
and said "the task is still running" sixteen seconds early. The second is
restated against `TERMINAL_STATUSES` plus the two human-blocked statuses, so an
unknown status defaults to waiting rather than to a wrong answer, and the test
helper now walks the whole status path including a dwell in `waiting_for_tool`.

Verified live: "what is the weather in Barcelona right now?" answered in-turn
in 26 s with the current conditions, no disclaimer and no deflection; the three
live chat probes pass. 660 offline tests pass, ruff clean.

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

## Chat tools and origination are live, after two live-only defects (2026-08-09)

Deployed and verified on peter-sys; `[chat].auto_task` is true in production
with `max_tool_rounds = 3`. The offline suite was green at 654 and caught
neither defect the first live probe found. **The prompt selected one capability
when the turn had two:** the `if/elif` clause choice meant that once tools were
offered on every substantive turn, the task and no-tools clauses both became
unreachable, and production answered "check a weather service or app" — exactly
the sentence that wording was written to prevent. Repaired by composing a
clause per capability rather than selecting one. **The model wrote tool calls
as prose:** asked for two tools at once it emitted `tool_use` blocks into its
reply, because the control schema allows one `tool_id` per decision and gave it
no way to say "both"; repaired in wording — name the mechanism, name the
failure mode, and state that it is asked again after each result — rather than
by widening the schema, since the agent loop already owns the parallel path.

After both repairs: the time question answers from a real tool call, a
two-tool question answers both correctly, and the weather question starts a
task that completed having made `web_search` and `mcp.exa.get_contents` calls
through the ordinary disclosed-action path — chat-originated work running on
the same durable rails as operator-typed work, which was the point of
declining the ephemeral path. Two `CLAUDE.md` traps added and the stale
file/path-gating trap corrected. Evidence in
`build_history/chat/verification/LIVE_CHAT_TOOLS_2026-08-09.md`. Still
unverified: streaming — a three-round turn is silent for its whole duration,
and SSE stays deferred to v1.1.

## The chat turn can chain tools, and hands back the task it started (2026-08-09)

Chosen over a second ephemeral execution path for external tools, which was
investigated and declined: `BUILD_SPEC_PHASE5.md` §9 already forbids
`tools/call` outside a dispatched, disclosed task action, and the six checks in
`tools/gateway.py:_admit` are one conditional — dropping the action row drops
the disclosure record, idempotency, the argument binding, and the confirmation
gate together. The decisive objection was containment: chat cannot reach
external content today, so "external content enters memory only through
`ingest/containment.py`" holds by construction, and `web_search` in a chat turn
would let the model quote fetched text into a reply that commits and is
extracted with no external marking.

What landed instead. §6.1 step 6's ONE-round limit becomes
`[chat].max_tool_rounds` (default 3, ceiling 8): each round appends its
observation before the next decision, so a turn can search for what a read just
found, and the budget is enforced in `generate_response` rather than described
in the prompt — the test pins it by going red when the bound is removed. Step
2's file/path condition is gone: the router offered tools only when the message
said "file" or looked like a path, which is why "what time is it" answered "I
can't". It now offers a closed set of eight local builtins on any non-smalltalk
turn and lets the model choose, with every member re-proven against the
registry as `side_effect_level: "none"` and `confirmation_policy:
"not_required"` — a chat turn has no action row, so anything else in the offer
would only ever produce a denial the user reads as breakage. And
`ChatResponse` gains an optional `task: {task_id, goal}` so a client can offer
to open a started task without parsing the id out of prose.

**Removed:** the router's path regex and read/search intent split, plus the two
tests that only described them — the `~/` blind spot cost a tool offer only
while offers were path-gated. Seven new acceptance tests in
`tests/integration/test_chat_tools.py`; suite 654 passed, lint and format
clean. The cost is honest and worth watching: every substantive turn now makes
a control call (mostly already paid by same-day origination), and a
three-round turn is silent while it runs until SSE streaming lands in v1.1.

## A chat turn can start a task, and the model still cannot write one (2026-08-09)

By operator direction, origination stops being something the user has to
retype. When `[chat].auto_task` is true the control call runs even with no
tools offered, and the model may answer with `start_task` — at which point the
harness creates the task, and the reply naming it is rendered from the durable
row. Executed as the M17 pattern: `DECISIONS.md` entry, a `BUILD_SPEC.md` §6.1
amendment, and design v6 §3's closed threefold origination rule amended to
fourfold. Its two other clauses are untouched: a task still cannot create a
task, and there is still no event trigger.

The condition that makes this safe is structural rather than instructional:
**the `start_task` action has no goal field**, and the stored goal is the
user's message verbatim. The chat context carries retrieved memories and can
carry tool observations, so a model-authored goal would have been a path from
injected text to budgeted durable work; a decision-only signal is not, because
the worst an injection achieves is starting a task on the operator's own
words. That is `memory/answers.py`'s rule applied to origination — the model
selects, the harness supplies the words — and both boundary tests were made to
fail on demand by temporarily honouring `control["goal"]` before the code was
restored. The per-session cap is enforced in `originate()` rather than in the
prompt, because a limit the model is merely told about is not a limit.

Seven acceptance tests in `tests/integration/test_chat_origination.py`,
including the switch-off golden and two injection channels;
`test_task_origination_is_a_closed_surface` gains `chat.py` deliberately, with
its docstring naming the pair of tests that must not be weakened separately.
Suite 654 passed, lint and format clean. Shipped **on** in `config.toml`
(default false in code) at the operator's request, cap 3.

Known and accepted: task creation and the §5.1 turn commit are separate
transactions, so a lost optimistic race after origination leaves a real task
with no transcript turn — durable, visible in `/tasks`, never silent, and
bounded by the cap. This does not put external tools in the chat turn: the
gateway still admits an external call only against a dispatched action, so
"what's the weather?" is answered by the task the turn starts, not inline.

## Originated messages deliver over the reminder relay (2026-08-09)

The `nous-reminders` adapter now turns Phase 11 `message_delivered` events
into pushes: `HarnessNoticeSource` selects them alongside
`scheduled_task_notice`, joins `originated_messages` for the body, and
enqueues under `nous.originated_message`. The work was already in the
submodule's working tree at the start of this session; it was reviewed,
tested (51/51), and committed rather than written here.

Two stop lines moved, each in its own spec's §0.2 and each narrowly. Phase 11
§9's "any outbound third-party channel" and "New egress hosts or providers
for delivery" now admit the *existing* relay — same host, same provider, same
recipient, origination unchanged. Mobile §9's "content-free nudges ride the
existing reminder relay only" is narrowed to the transport rather than the
payload, leaving the push-SDK prohibition and the single-transport rule
intact.

The part worth being blunt about: the live adapter runs against ntfy.sh with
`NTFY_PRIVATE_MODE=false`, so this sends the message body — up to 16 KiB —
in plaintext to a third-party server. Reminder titles already went that way;
the payload class is what changed, from short user-authored titles to
composed narrative about tasks and mail. The alternative was offered
(`NTFY_PRIVATE_MODE=true` reverts every push to "You have a reminder due
now." with content readable only from the inbox) and the content-carrying
option was chosen deliberately. That switch stays the entire control — no code
change reverses it.

Nothing is deployed: the adapter container needs a rebuild first, and
`parked_action_reminder` is still the only ratified class, so it is the only
thing that can reach this path.

## The no-tools refusal names the task route (2026-08-09)

`BUILD_SPEC.md` §6.2's no-tools clause gains one sentence: when a durable task
could do the thing, say so and say the user can ask for it to be run as one.
The refusal is still plain and simulating an action is still forbidden — the
2026-07-13 half is untouched, and is now held by a test instead of by the spec
alone.

This is the other half of MB7. Building task creation into the app gave the
answer a place to go; without this, the phone still dead-ended on "I can't
search the internet", which was true and unhelpful. The 2026-07-13 entry that
introduced the clause ends "external search with Phase 4; until then the honest
answer is a refusal, not theater" — Phase 4 shipped, `web_search` has 71
completions, and nobody went back to the refusal. A denial written for a system
with no search outlived the system it described.

The wording stops short deliberately: the model may name the task route but not
offer to take it. Origination is the human's under v6 §3 and the chat path
cannot reach `POST /task`, so "I'll make that a task" would be a promise the
runtime cannot keep — the same defect class as the simulated `Action:` blocks
the first amendment removed.

It took three wordings and two probes, and the failures are the useful part.
The first wording deployed green and did nothing: the live weather question
still answered "check a weather service or app". A bare imperative fixed that
and immediately produced "Would you like me to set that up for you?" — the
offer the path cannot honor. Worse, the probe that chose it was assembling
without core memory or retrieval, so it passed a question production was still
failing; the tell was the live reply saying "on your iPhone", which is core
memory talking. Re-probed against the real context, the model's "I cannot
provide real-time information" reflex needed the categories named outright —
weather, news, prices, page state. Real-time violations went 2 of 4 → 1 of 4,
and the survivor answers from retrieved memory rather than refusing, which is
different behavior. Live through `POST /chat`, the original question now names
the task route 3 for 3.

The durable lesson, added to the spec and the module: probe a prompt against a
context carrying core memory and retrieval, or the probe is easier than
production and will approve a wording that does not work. `tests/unit/
test_context.py` pins the properties rather than the prose and was written
failing first. Suite 647 passed, ruff and format clean, deployed and verified
live. Declined and recorded: offering `web_search` on chat turns, and an
infrastructure-side guarantee by post-processing model output.

## MB7: task origination from the device (2026-08-09)

The phone can now ask Nous to work on something. `createTask` in
`src/api/client.ts` posts a goal to `POST /task` — already companion-classed,
so the harness gained no code, no route, and no dependency — and
`app/new-task.tsx` composes it behind a `+` on the Tasks tab. The screen sends
a goal string and nothing else: budgets, deadline, planning, and every
confirmation gate stay server-side, and no partition is ever sent.

This came out of a real dead end. Asked about the weather from the phone, Nous
said it could not search, which was true and correctly reported: chat turns are
offered tools only when the message names a file or path (`BUILD_SPEC.md:338`,
`router/rules.py:92-104`), so with no candidates `chat.py:250` injects
`NO_TOOLS_CLAUSE` and the model says plainly that it cannot act. `web_search`
was never broken — 71 completions, last `2026-08-08T16:38` — but it lives in
the agent loop, so only a task reaches it, and the app had no way to make one.
The gap was not the tool, the router, or the model; it was that the one path to
a tool was unreachable from the device.

Nothing is queued and nothing is retried: a creation that never landed leaves
the goal in the box with the reason shown (§6.6). No idempotency key was added,
deliberately — it would be the first half of the retry machinery §9 forbids, so
a response lost after commit leaves a task the list reconciles and the human
cancels. Declined for now: offering `web_search` on chat turns, which
contradicts `BUILD_SPEC.md:338` and needs the M17 pattern rather than a
convenience edit. One deviation recorded — §1's app enumeration says "task
list/detail/cancel" while §5.1's normative table and §0's ground rules both
have the app creating tasks; the table governs and §0.2 is untouched.

Tests were written first and observed failing: five client tests (goal-only
body, optional session link, no partition, a 403 carrying its reason, no retry)
and four screen tests (creates and navigates, refuses an empty goal, shows the
failure without queuing or navigating, surfaces the refusal text). App suite
103/103, typecheck, lint, and format clean. Live over the phone's own path, a
companion `POST /task` with an empty goal returns 422 from
`store/tasks.py:274` — reach and validation proven while creating nothing —
and `GET /memory` still 404s on the same token. No device build has run the
screen yet; the open MB5/MB6 ceremonies gain one item, creating a task from the
phone and watching it reach `web_search`.

## MB6: pairing removed, conversation sessions, interface rebuilt (2026-08-09)

Three operator-directed changes to the mobile interface, two of which crossed
stop lines this spec owns and were executed as the M17 pattern.
`BUILD_SPEC_MOBILE.md` §0.2 no longer reads "None": it names three amendments
to its own §9 and nothing else.

**Pairing is gone, and so is the machinery under it.** The origin and companion
token are compiled in from `NOUS_ORIGIN` and `NOUS_COMPANION_TOKEN`, read only
by `src/config.ts`. Removed rather than repaired: `src/auth/storage.ts`, the
pairing screen, the `unpaired`/`paired` states, sign-out, and the
`expo-secure-store` dependency — an enclave copy of bytes already in the bundle
protects nothing, and §9 now forbids a second credential source outright. A
build missing either value renders instructions and constructs no client, so an
unconfigured app cannot make a request rather than making unauthenticated ones.
The harness gained no code: `require_bearer = "always"`, the bearer dependency,
and §5.1's route table are untouched, and `nous-provision show` now prints
build exports instead of a pairing payload. The cost, accepted: the bundle
holds a secret, which turns the existing EAS and App Store stop lines from
posture into load-bearing exclusions, and rotation is now a rebuild.

**Conversation sessions (§6.5a).** One tap opens a hands-free loop — listen,
end the utterance on silence, transcribe, send, speak, listen again — and one
tap or backgrounding leaves it. Auto-send and autoplay are now legal there and
nowhere else; always-on capture was narrowed rather than lifted, and a wake
word stays out entirely. The two pieces carrying the risk are pure and tested:
`src/voice/vad.ts` decides utterance boundaries from metering levels alone, and
`src/voice/conversation.ts` holds the session machine with injected
collaborators. Its client is typed to `chat`, `transcribe`, and `speak`, so
§9's unamended line on speech as a confirmation input is a compile-time
property rather than a runtime check. Empty transcripts never send, any failure
ends the session with its reason and queues nothing, and the transcript that
was sent renders verbatim as the user turn — the compensating control for the
review step the loop removes.

**Interface.** Routes moved under `app/(tabs)/` for a real tab bar, `src/theme/`
replaced the flat stylesheet with tokens resolved per colour scheme, and every
screen was rebuilt on it. §6.4's inert rendering survived unchanged and is
still pinned by test. `@expo/vector-icons` and `expo-haptics` were added as §2
dependencies with an app-repo entry; animation stays on core `Animated`.

**`expo-av` → `expo-audio`**, raised by the operator mid-work and confirmed
from the release evidence: every other Expo package tracks the SDK at `~57.x`
while `expo-av` sits at `16.0.8` with three consecutive no-change releases, and
`expo-audio@57.0.3` is the module on the SDK line. The port sits behind an
unchanged `VoiceAudio` interface. Metering now comes from `getStatus()` polling
rather than an event, so the sampling clock is ours and is cleared on every
recording exit path — a leaked interval would poll a stopped recorder for the
life of the app, and there is a test for that.

Green: 646 harness tests, `ruff` clean; 94 app tests, `tsc --noEmit`, ESLint,
and Prettier clean. Owed: the physical ceremonies, which MB6 extends with one
conversation session end to end and a revocation drill that now ends in a
rebuild.

## Mobile voice UI is implemented; physical voice and MB5 gates remain open (2026-08-08)

The activated MB5 voice UI is built in `nous-mobile`. A launch validation probe
hides all audio controls on 404/409 and exposes them only against the enabled
voice contract. Press-in starts one 16 kHz mono PCM utterance; release, the
120-second client bound, app inactivity, or unmount stops it. STT returns only
to the editable composer and cannot call `/chat`; the existing Send tap remains
the sole commit. TTS is an explicit `Listen` action on assistant turns only,
never autoplay, and voice is absent from every task/confirmation screen.

Expo AV's native API necessarily uses operation-scoped cache files rather than
in-memory recording/playback. The app decision log records the narrow direct
`expo-file-system` addition and the retention interpretation: every capture and
synthesized WAV is deleted on success, error, cancellation, replacement,
backgrounding, and disposal. No audio enters React state, preferences,
SecureStore, logs, events, or another network path.

Tests were red first. The complete app gate now passes 77 tests / 13 suites,
strict TypeScript, ESLint, and Prettier; a telemetry-disabled iOS export bundles
1,161 modules into 2.5 MB Hermes. This closes the app implementation only.
Real microphone permission, PCM compatibility, cache inspection, tailnet
STT/review/chat/TTS, latency, and the wider MB5 physical-phone ceremony remain
pending in `LIVE_VOICE_IO.md` and `LIVE_MOBILE_V1.md`.

## MB5 hardening is implemented; its physical-phone gate remains open (2026-08-08)

The active MB5 app scope is built in `nous-mobile`: an opaque top-level cover
now replaces every inactive/background app-switcher snapshot without
unmounting the route underneath, and release builds discard all five console
levels so request bodies, response bodies, origins, and credentials cannot
reach an app console. Four tests were red first and now cover the state
transitions, mounted-content guarantee, release suppression, and unchanged
development console; focused TypeScript and lint checks are clean.

The full offline gates are green: app 57 tests / 9 suites, strict TypeScript,
ESLint, and Prettier; a telemetry-disabled local iOS export bundled 1,126
modules into a 2.4 MB Hermes artifact; harness 646 tests with 6 live tests
deselected, Ruff check, and Ruff format. The export is not an Xcode-signed
device build and is recorded as such.

One pre-existing scaffold dependency keeps the exact-list check open:
`expo-status-bar` is unused and neither named in §2 nor covered by the router
peer decision. Removal is the proposed disposition and awaits the required
operator approval; no MB5 dependency was added.

The voice disposition in this earlier same-day entry was superseded when the
harness endpoints and mobile UI were implemented; see the entry above. The
physical ceremony remains truthfully pending: no physical iPhone, Mac/Xcode
signing environment, Face ID prompt, switcher snapshot, microphone path, or
phone-side tailnet/revocation drill exists in this Linux workspace. MB5 and
mobile v1 are therefore not yet green.

## Parked actions can be confirmed from the phone (2026-08-08)

MB4 in `nous-mobile`, and zero harness changes — every route it uses was
already built and already companion-classed. Tasks list with the ones waiting
on you first; the detail screen composes the disclosure from the `actions` and
`external_calls` rows, the same fields the CLI uses, because there is no
stored disclosure prose to render even if we wanted one.

The confirm act is fresh fetch → biometric → send, extracted into
`src/tasks/confirm.ts` so its order is testable, and it takes a task id rather
than an action id: a screen left open confirms whatever the server is parked
on now, or reports the task moved on. The server re-derives the binding and
would refuse a superseded action regardless, but that backstop should not be
the only thing between a stale screen and a wrong external write. The body
carries `action_id` alone; the app runs no binding check of its own.

No decline endpoint was invented — the CLI's three options (approve, leave
parked, cancel) are the app's three. Two things stayed out and are recorded in
the app's `DECISIONS.md`: answering a question (`/reply` is in no milestone,
so the screen says answering happens at the terminal rather than showing a
parked task as idle) and task creation (§8 Q5, whether it needs biometric, is
unanswered, and building it would answer that by implication). 53 tests, types
and lint clean; the device-side offline and Face ID paths are owed to MB5's
ceremony.

## A step may no longer re-decide one tool without end (2026-08-08)

The fingerprint rule compares arguments and the receipt rule compares results,
so both are blind to the same intent reworded — which is what actually happens.
Nine of the ten step-tool pairs with three or more calls varied their
arguments; the two worst reached nine and eight `web_search` decisions on one
step, ending in a failed task and a 100-second one.

A step that dispatches one tool past `max_step_tool_dispatches` withdraws that
tool for the rest of the step. Per tool rather than per step, so a search step
that has exhausted `web_search` keeps the fetch fallback it should have used;
only when nothing callable is left is the next decision forced to
`complete_step` or `revise_plan`. Both refusals name the legal move.

Counted as dispatch decisions, not actions — a `call_tools` batch counts once
however wide it is. The first draft counted actions, which a parallel batch
inflates, and recounting also re-read the data: the six-path case is four
decisions, not excessive, while the two search loops are eight and nine against
a legitimate maximum of five. Two suite regressions caught a second error, that
tools the step never held were being intercepted here instead of reaching
`action_denied` with their strike.

Verified live on the case that could have broken: a two-restaurant menu task
completed with `exa.search` running two actions from one dispatch decision and
`get_contents` three actions across two, no misfire. What is not verified is the
mechanism firing against real traffic — its trigger fired three times in a
fortnight — nor that six is the right number. It is fitted to ten samples and
lives in `AgentSettings`.

## Events no longer evict the receipts they sit beside (2026-08-08)

From decomposing a 100.2s live task: 63% of it was prefill, and two calls in it
restored at 2,786 tokens and re-prefilled 15,759 in 13.27s each — one of them
carrying only ~1,200 tokens of new content.

`recent_observations` took the newest twelve across actions *and* events
merged, so every recorded event pushed the oldest receipt out. That both loses
evidence — a loop the agent is already reporting as `loop_detected` evicts the
receipts its criteria resolve against — and moves the first observation, which
is where the prompt's stable prefix ends. Each source now has its own cap, 16
actions and 8 events, and the union is no longer truncated; the token budget
still bounds the total, so §6.2's overflow rule is untouched.

Two hypotheses were measured and thrown away before this one, both mine. There
was no budget eviction at all — all twelve observations fitted inside the
24,000 budget — so raising it would have fixed nothing. And the identical-
observation loop threshold fired correctly: only three of the task's eight
searches were identical, the other five being distinct queries no such check
catches, so lowering it would save ~4s while spending revision budget.

The correctness half has a test: fifteen receipts interleaved with fifteen
events now all survive, where before only the last six did. The latency half
shows only on tasks that exceed the window and is not yet verified live.

## The latency repairs, verified on the running deployment (2026-08-08)

Deployed `668e08a` and measured it live. Median KV-cache reuse across eleven
agent-sized calls is **78.2% against a 30.2% baseline**, and **one call of
eleven was fully cold against 46 of 108** before — the one being the first call
after the restart, when the cache is empty by construction. The clearest single
number: an 11,550-token prompt re-prefilling 305 tokens in 0.79s, where before
a prompt that size re-prefilled in full at every step transition.

Two live tasks, both completed with zero revisions, zero failures and no dead
path. The search step wrote `latest.output.body.results` — the exact HTTP
envelope path historically got wrong as `latest.output.results` — which is the
defect the observed-path offer exists to prevent.

Migration `0021` adds `idx_actions_tool`. The new per-tool receipt lookup fell
through to a full scan of `actions`, which only grows; it was found by checking
the query plan before deploying, not after. Run against a copy of the live
database first: version 20 → 21, integrity ok, 385 actions and 336 memories
intact, idempotent on a second run.

Two rows still sit near 33% reuse, and they are the planning calls: the
1504-token instruction behind the volatile boundary is a known, deliberately
unrepaired cost. What is not yet verified is the thing that actually matters —
the effect on the 29% failure rate and the slow tail. That needs another
fortnight of real use, and the verification record says how to re-measure it.

## The plan grammar refuses a criterion commit would reject (2026-08-08)

From measuring planner latency rather than from a failed task. Across 98 tasks
since 2026-07-25 the planner made 202 model calls totalling ~46 minutes: first
plans median 9.1s, revisions 19.6s, and 35 retries after a rejected plan.
Sixteen of those 35 were `P2_EVIDENCE_REQUIRED` — an `observational` criterion
with no evidence path, a shape `PLAN_SCHEMA` permitted and `validate_plan`
could only reject, costing a full second planning call each time.

The criterion is now a `oneOf` over the three verification classes, each
requiring the field its class needs. Nothing was removed: `validate_plan` keeps
all four rules and stays the enforcement boundary, because the grammar is
enforced by llama.cpp and not by us. What replaced the old shape is the
guarantee that the two artifacts agree — a closure test derives the minimal
criterion each schema branch permits and requires commit to accept every one,
so a fourth branch cannot be added without the validator following it.
Confirmed against the live server: the grammar compiles under `strict: true`
and a real planning call returned a plan whose every criterion was complete.

The same measurement found the larger cost, repaired in the paragraphs below:
65% of all model time was prefill at 30% median KV-cache reuse.

Two things checked and disproved before being acted on. Slot contention: this
llama.cpp build enables the prompt cache with an 8 GiB RAM limit and saves idle
slots to it, so reuse spans far more prompt families than there are slots — a
probe rotating three families over four iterations held 74–83% reuse on the
existing two slots, and no `--parallel` change is warranted. Finer context
checkpoints: they would cut the remaining planner re-prefill without touching
the prompt, but each is ~150–165 MiB of recurrent state, the cache already runs
at its 8 GiB ceiling and evicts, and the host has 2.9 GB available with 11.4 GB
already in swap. Not affordable at 15 GB; the analysis record carries the
rebalance worth trying before any memory is bought.

## The planner stops guessing evidence paths (2026-08-08)

The worst driver of slow, failing tasks, from the same latency review: 14 of 98
tasks wrote a criterion whose evidence path never resolves, and those ran a
median 170s against 43s and failed half the time against a quarter. Every wrong
path was a guess at a field name whose correct spelling was already in a stored
receipt — `mcp_result.event_id` for a tool that returns `mcp_result.event`,
`mcp_result.events` for one that returns `results`.

A planning call now carries, per callable tool, the paths that tool has actually
produced. Built on `resolvable_paths`, the projection the dead-path refusal
already uses, so there is one definition of what a receipt path may look like
rather than two. Descriptive only: the callable set is unchanged and the gateway
still decides. A tool with no successful receipt is offered nothing, because
inventing a shape would manufacture the defect this prevents.

Writing the adversarial test found a real gap in that shared primitive:
`_PATH_SEGMENT` had no length bound, so a credential-shaped key
(`key-AKIA…-suffix`) passed the charset test intact. Segments are now bounded and
screened by the secret detector. That hole predates this change — the refusal
path has rendered server-chosen key names since the dead-path repair — so an
existing exposure closed with it.

Because the segments are names a hostile MCP server chooses, the block travels
fenced in a user-role message and never joins the system message; values are
never projected at all. Three security tests under new directory invariant 10
drive a hostile payload through the real store into a real prompt.

Measured twice on the live model against real observed shapes: dead paths fell
4→2 and 3→1 across six goals, for 608 tokens on planning calls only.

## Callable tool schemas leave the cached prefix (2026-08-08)

The largest of the three prefill faults: 46 of 151 logged requests were fully
cold, no reuse at all, 239s of the 507s total prefill. `graph.py` passes the
*active step's* tool schemas into the leading system message and `plan.py` the
goal-wide allowlist, so message 0 itself changed at every step transition and
every planning call — and a change there invalidates the whole cached prompt,
which no amount of cache memory can help. 51 distinct leading-block shapes in
the window against 46 cold requests.

Moved, not relaxed. The obvious repair — full registry schemas cached, the
step-allowed subset named at the tail — was rejected for trading a prompt-level
guard for cache reuse. Keeping the callable set step-scoped and moving only the
block gets the same reuse and changes no authority; `gateway.py:190` was
already the enforcement boundary. A step transition goes from 14.6% reuse
(1.77s) to 75.4% (0.84s) on a 2.1k fixture, and live those transitions were
full cold prefills averaging ~5.2s.

Behavior verified before landing, because the reverted experiment below made
that non-optional: six decision fixtures through both shapes gave identical
decisions, no out-of-step call, no invalid decision. The rule that reconciles
the two results — reference data may move for cache reasons, instructions may
not, because position is part of how an instruction works.

## Hoisting the planning rules: tried, measured, reverted (2026-08-08)

With the volatile boundary moved, the 1504-token planning instruction was the
only large block left behind it, and hoisting it into the cached system block
cut a planning call's re-prefill from 4934 tokens to 516 — 4.17s to 0.75s. It
lost anyway. Over 12 real goals the model planned 29 steps hoisted against 19
trailing, reproducibly, at zero change in rule violations; leaving only the
efficiency rule in the tail gave 24. An extra plan step costs a decision call
at 8–14s, so ~0.83 extra steps per task outweighs ~5.8s of prefill saved, and
it spends `max_steps`, already 5 of 22 budget deaths. Reverted whole — no
parameter, no branch, no flag left behind. The two tests that assert those
rules reach the planner now read the whole assembled prompt instead of one
message, so neither had to change and neither would change if this is tried
again.

## Agent context is ordered by rate of change (2026-08-08)

`[TASK STATE]` sat at message index 1 carrying `task.status`,
`budget_remaining`, and each step's `status` — fields that change after every
tool call and every step completion — ahead of prior-task context, retrieved
memory, and the whole observation stack. Since llama.cpp reuses KV by longest
common prefix, the prefix broke there and up to ~12k tokens of receipts were
re-read on nearly every call. That is why a plan revision cost 19.6s against
9.1s for a first plan: same model, same schema, more context behind the break.

Invariant 4 in `tests/unit/CLAUDE.md` already said this, and the 2026-07-31
repair that moved the clock out of the system message was the same fault one
block over. Neither was ever asserted for the agent context. It is now: a unit
test takes the longest common prefix of two assemblies that differ only by a
spent tool call and a completed step, and requires every observation to fall
inside it. It failed at `shared = 1` before the change.

Nothing was added to keep the old shape alive. The goal and plan shape stay
where §6.2 puts them and a new `[TASK PROGRESS]` block carries status and
budgets to the tail beside the instant. Splitting beat relocating the whole
block on measurement — 196 tokens median against 23 for the volatile subset
across 167 live plans — so moving all of it would have parked static plan text
in the volatile region. `active_step_hint` already named the active step in the
instruction, so nothing read the moved fields positionally.

Verified live on a real assembled context: 3749 tokens re-prefilled in 3.26s
before, 516 in 0.72s after — 88% reuse, 2.54s saved per iteration at 4.3k
tokens and proportionally more at the live p90 of 8k.

## A parallel batch is one observation for a criterion (2026-08-08)

The first live parallel batches ran today and `task_9c6e0837` died on
`max_steps` with nothing completed. The batches themselves were correct —
three `exa` calls admitted, executed concurrently, and settled in declared
order in under two seconds. What failed was the gate after them.

`latest` meant two things. `evaluate_observational` resolves it against every
receipt in the step's lineage, newest first, with a comment saying why: a step
may mix tools with different envelopes, and a later MCP fetch must not erase an
earlier search observation. The deterministic validators —
`observation_field_true` and `observation_equals` — resolved it through
`_observation`, which returned `receipts[-1]`, the newest receipt alone. A
parallel batch put three mixed-envelope receipts on one step, `latest` was the
third, and all three criteria named `output.mcp_result.results`, a field only
the first member's search receipt carried. Every retry failed identically:
three refusals, `repeated_completion_refusal`, a revision, the same shape
again, until the step budget went.

`latest` now resolves across the newest *dispatch* for the deterministic
validators — every member of a batch, in declared order, since the members are
concurrent and no one of them is newer. Deliberately narrower than the
observational search: a deterministic gate judges the most recent dispatch, so
a retry that failed cannot pass on a receipt an earlier attempt earned. Both
halves have a test, the second one guarding exactly that.

Not repaired, and not this mechanism's fault: the planner wrote three
differently-worded criteria that compiled to the same validator expression, so
the step now completes on the search member alone. And two `finish` decisions
were truncated at `max_output_tokens_finish = 2048` trying to emit three menus.

## Acknowledging a snapshot refreshes the registry (2026-08-08)

A defect in the same day's parallel ratification, found while ratifying
`mcp.exa.search` and `mcp.exa.get_contents` on the live deployment. `_specs`
computes `parallel_safe` from whether the acknowledged snapshot is the current
one, and registration happens on connect — so the acknowledgment is the moment
a ratification becomes true. `PUT /mcp/servers/{name}/policy/{tool}` reconnects;
`POST /mcp/servers/{name}/ack/{tool}` did not. Setting the policy therefore
registered the tool while it was still unacknowledged, the acknowledgment
changed only the database, and both exa tools sat ratified in
`mcp_tool_policies` and ineligible in the running registry — a permission that
read as granted in one place and absent in the other.

Repaired rather than worked around: the ack route now refreshes on the same
terms as the policy write, `server.enabled and hasattr(manager, "reconnect")`,
with the same 502 on failure. The acknowledgment was harmless to skip before
today because no `ToolSpec` field depended on it; making it load-bearing
without making its route refresh was the fault. No test covered the policy
route's refresh either, which is how the missing half went unnoticed — one now
covers both, asserting the operator surface never leaves the registry stale.

## The stdio bridges serve calls concurrently, and exa is ratified (2026-08-08)

The parallel ratification landed earlier today could not have paid: every one
of our MCP bridges ran on `servers/stdio_mcp.py`'s single synchronous
`for line in sys.stdin:` loop, so concurrent `tools/call` requests queued
inside the server whatever the host admitted. `run_server` now dispatches
`tools/call` to a `ThreadPoolExecutor` and serializes stdout behind one lock —
two half-written lines interleaved would corrupt the framing for every later
message, not only the two that collided. The handshake and `tools/list` stay
on the reader thread so a bridge cannot answer `initialize` after the call
that followed it, and the pool is drained on stdin close so an in-flight
answer is never dropped.

`max_workers` defaults to 1, which is byte-identical to the old behavior, and
is a per-bridge opt-in because concurrency is only safe for a handler sharing
no mutable state. `gmail_bridge` and `gcal_bridge` cache an OAuth access token
in module globals and stay serial; `exa`, `firecrawl`, and `search` build every
request from scratch and take 4, matching the host's batch width cap. The three
new contract tests assert overlap with a barrier rather than a stopwatch, that
a response carries its own id when calls finish out of order, and that the
default still serves one at a time.

## MCP tools can be ratified parallel-safe, one at a time (2026-08-08)

Operator direction after the review of why the parallel-read path had run five
times in three weeks: every search-and-fetch step routes through `mcp.exa.*`,
and the registry refused parallel eligibility to every MCP tool outright.
Phase 5 §9 is deliberately unamended — `readOnlyHint` is server-supplied
content and still authority for nothing; `mcp/client.py` carries a server's
annotations into the snapshot hash and `manager.py` reads none of them for
policy, which is now asserted by a test rather than left to inspection. What
migration `0020` adds is the operator supplying the signal the host cannot
derive, since every MCP tool registers at `side_effect_level="external"`,
reads included.

`mcp_tool_policies.parallel_safe` is settable only through
`mcp policy <server> <tool> --parallel-safe`, is refused unless confirmation
is already relaxed, and grants `ToolSpec.parallel_safe` only when
`acked_snapshot_sha256` matches the tool's current snapshot. Three operator
acts, and drift revokes all of them together because `apply_discovery` already
reverts the whole policy row. No second allowlist guards it: an MCP tool with
no policy registers at `confirmation_policy: "always"`, which the registry's
existing unsafe-combination check refuses, so ineligibility is structural
rather than a list to keep in sync. Verified against a copy of the live
database — schema 20, 15 existing policies all defaulting to unratified.

**No tool has been ratified, and for our own bridges it would not help yet.**
`servers/stdio_mcp.py` serves every bridge from a single synchronous
`for line in sys.stdin:` loop, so exa, firecrawl, search, gmail and gcal each
handle one request to completion before reading the next. Concurrent
`tools/call` against them serializes at the server, whatever the host admits.
Making that loop concurrent is a separate piece of work and its own decision.

## The retirement and unified dispatch are live (2026-08-08)

Deployed `4f4d2f2` to peter-sys and verified migration `0019` against the live
database: the `checkpoints` table and `tasks.checkpoint_id` are gone, 170
tasks / 372 actions / 241 plans / 9,031 events / 324 memories intact,
`integrity_check ok`, no foreign-key violations, and the 900 historical
`checkpoint_written` rows still in `events` because that record is append-only.
The running image was interrogated directly rather than inferred from a
successful build: `tasks.write_checkpoint` is gone, `_dispatch` and
`_settle_actions` are present. A pre-migration snapshot was taken with the
SQLite backup API to `/data/harness.db.pre-0019` alongside the 03:30Z daily
backup on both disks. Record:
`build_history/phase3/verification/CHECKPOINT_RETIREMENT_VERIFICATION.md`.

The deploy also carried seven commits that had never shipped, including
`a13119e`'s `P5_REVISION_CHANGES_NOTHING`. Its absence is why `task_a9974544`
died at 04:01Z: it committed one genuine revision, then re-committed that same
plan step for step twice more, spending all of `max_plan_revisions` on two
no-ops with no `plan_rejected` event anywhere. The previously running image was
built three hours before that guard was committed.

`/health` still reports `degraded`, correctly. Three jobs have been `dead`
since 2026-08-06T17:32 from a llama.cpp cold-start 503 under the pre-backoff
retry policy; that fault is already fixed in `[jobs]`, but a dead job whose
task has since gone terminal can never leave `dead`, and both of these tasks
are terminal. The health predicate is pinned by residue. Left open for a
decision rather than cleared by hand.

## Two duplicated mechanisms retired from the agent store (2026-08-07)

Not a milestone; an overengineering review of the tree, measured against the
live database rather than the source alone. The `checkpoints` table is gone
(migration `0019`): it was the pre-LangGraph resumption record, superseded by
`graph_checkpoints` at migration `0014`, and it had kept being written from
about a dozen sites inside the §5.1 contracts while nothing read it — 886 rows
and 886 `checkpoint_written` events on peter-sys, reachable only through a
`task_detail` key no client consumed. Removed with it: `tasks.checkpoint_id`,
the `checkpoint_written` event type, the `checkpoint_every_read_steps` budget,
and the `side_effect` flag that existed only to decide whether to write a
checkpoint. Historical `checkpoint_written` rows stay in `events`, which is
append-only. Separately, the 2026-07-27 parallel-read amendment had left two
implementations of one guarantee — `dispatch_action_batch` beside
`dispatch_action`, `complete_action_batch` beside `complete_action`, each
re-deriving the same spend arithmetic, pointer, replay check, and events, for
a path that ran five times in three weeks. They are now `_dispatch` and
`_settle_actions` with the public names as width adapters; width governs what
a dispatch may carry, never how it settles, and a width-one batch keeps the
confirmation gate the batch contract used to refuse. Both changes amend
`BUILD_SPEC_PHASE3.md` §5 and §5.1 at MUST level, ratified before any code was
written. Also retired: seven phase-gate report generators whose reports are
already archived in `docs/gates/` and which no test imported (~1,200 lines);
`external_gates` and `initiative_gates` stay because tests import from them.
Migration `0019` was verified against a copy of the live database — 886
checkpoint rows and the column dropped, 169 tasks, 365 actions, and 8,890
events intact, integrity clean, no foreign-key violations. Full suite 615
passed, ruff check and format clean.

## A large tool result stays citable (2026-08-07)

Not a milestone; the second of two repairs taken from the Prime Agent
write-up, whose portable claim is that an agent should compute over a large
result rather than read a prefix of one. Their persistent-kernel version of
that is unadoptable here — a REPL is a universal tool and would bypass the
gateway entirely — but the observation cap is the same economics without
touching the execution boundary. `cap_output` replaced any over-limit output
with a text preview of its JSON, and because `normalized.output` is the
receipt's `output`, that was the last gate before a result became both
model-visible and citable: the body parsed as nothing, the last item was cut
mid-token, and every `latest.output.<field>` path into it died — the same
dead-evidence failure the P2 rules exist to answer, reached this time by a
result that was merely large. The cap now sheds whole results first, leaves
survivors unaltered, states the loss as `items_omitted`, and keeps the text
preview only as the fallback for a shape with no item small enough to keep.
Width is chosen by measuring each candidate, so the output is bounded
regardless of monotonicity. `drop_redacted_results` and `cap_output` now share
`_results_container`, since one drops items that hit the detector and the other
drops items that do not fit, and a shape only one recognized would be scrubbed
but not projected. Fixing this made the scrub-before-cap order genuinely
load-bearing: the density cutoff is what fails a mostly-secret body closed, and
it can only count the tail if it runs first. The module docstring always
claimed that order and nothing asserted it — `cap_output` and `normalize` had
no test anywhere — so `tests/unit/test_observation.py` now does, and was
verified to fail with the two swapped. Nothing was removed. Added `tests/unit/`
invariant 11. 609 passed, 6 deselected; ruff check and format clean.

## The revision budget is spent on repairs again (2026-08-07)

Not a milestone; a repair on `flow-repair-2026-07-29`. `max_plan_revisions`
budgets repairs, but `commit_plan(revision=True)` charged it for any plan at
all, including one identical to the plan already in force. Such a revision
leaves the loop bit-identical, so the next iteration decides the same way and
the whole budget goes on plans that were never changed — the task dies on
`max_plan_revisions` having attempted zero repairs, and the audit cannot tell
that apart from three real attempts that failed. The red test drives a model
that always revises with the plan it has and reproduced exactly that:
`revisions: 2, steps: 3, tool_calls: 0`, `completed_steps: []`,
`plan_committed → plan_revised → plan_revised → budget_exhausted`, not one
`plan_rejected`. `P5_REVISION_CHANGES_NOTHING` now refuses an unchanged
revision at commit — the third rule in the `P5_REVISION_PROGRESS` /
`P2_EVIDENCE_NEEDS_A_TOOL` family, placed there for the same reason, that
commit is the last point where a repair prompt still exists — and its repair
names all three ways out rather than only saying that something must change.
The comparison is a new `tasks.step_shape`/`plan_shape` pair kept deliberately
separate from `step_identity`, which must keep omitting the completion
criteria so a criterion-only repair does not orphan its receipts; this needs
them included to see that repair as a change. Fixing the first fault surfaced
a second, pre-existing one: `plan.produce` fails the task and re-raises, and
`plan_task` catches that but `graph.revise_plan` and
`execution.deny_decision_or_revise` did not, so a revision rejected on both
attempts crashed the iteration on top of a task that had already terminated
with a recorded reason. Both now catch it. Nothing was removed. Added
`tests/integration/` invariant 13 — terminating on a budget and spending it on
progress are different guarantees, and only the first was covered. 604 passed,
6 deselected; ruff check and format clean.

## Context surface restructured for the Claude 5 rules (2026-08-07)

Not a milestone; no harness code changed. Anthropic's context-engineering post
for the Claude 5 generation argues that upfront guidance should become
progressively-disclosed skills, that repeated instructions should be stated
once, and that filesystem-derivable facts should be deleted. `CLAUDE.md` had
drifted the other way — it gained a paragraph per ratified phase and was
carrying three kinds of dead weight. **Removed**: the `Responses and scope`
section, which restated the Claude Code session prompt almost verbatim; the
`docs/` subdirectory listing, which `ls` already answers; and the ~50 lines of
per-phase stop-line prose, which now live in a new `phase-posture` skill that
surfaces on grants, initiative, lifecycle, mobile, and entry-gate work. The
root file keeps a six-row posture table pointing at that skill and each spec's
§9, so nothing is silently out of reach. The component recipes moved the same
way, into an `extend-nous` skill that points at each registration point's own
rejection list — `register`'s twenty `ToolRegistrationError` cases and the
migration runner's pragma check are stricter and more current than any prose
restatement of them, which is the post's "rich references over descriptions"
rule applied to our own code. What replaced the removals is
mechanism a new reader cannot get from the tree: a behavioral package map, the
two control flows, and a table mapping each invariant to the code that enforces
it. The untracked `CLAUDE.new.md` draft was folded in and deleted rather than
left as a second source of truth. `tests/CLAUDE.md` and the `run-tests` skill
were split along one seam — the skill owns how to run a test, the doc owns how
to write one — removing about forty lines of mutual restatement. Every
MUST/MUST NOT in the old file was checked to survive somewhere; three that had
not (milestones proceed strictly in order, respect every spec's §9 stop lines,
and the `injection_allowed = 1` CHECK) were restored.

## MB3 — the app exists, and cannot be verified from here (2026-08-07)

`nous-mobile` was created at operator direction (`/root/nous-mobile`: Expo
SDK 57, React Native 0.86, TypeScript strict, expo-router, tests colocated,
its own `DECISIONS.md`). Built: pairing, app lock, the typed API client, chat
with a fresh-session default, and the session switcher. The harness half is
`nous-provision` — `mint` prints a token to export, `show` prints the
`{origin, companion_token}` payload — which writes no file, no event, and no
config, because the token is meant to exist in the server environment and the
device enclave and nowhere else. The origin it prints is the tailnet HTTPS
name, never `host:port`, so the device is not taught a route around the
proxy. §6.3's QR is a printed payload instead: rendering one needs an encoder
the harness allowlist has no package for, and scanning one needs a camera
package §2's exhaustive app allowlist does not contain — two dependency
amendments to save one paste, and additive later if wanted.

The two app-side decisions worth naming are both about not overreaching.
Pairing lands in `locked`, never `ready`, because possessing the payload is
not being the person; and a 401 lands in `unpaired` with the credential
wiped, never `locked`, because a Face ID prompt would suggest a face can
recover a token the server has refused. A resumed session honestly reports
that earlier turns are on the server: `GET /sessions` returns titles, not
transcripts, and a transcript endpoint would be a third harness delta beyond
§1's exhaustive two.

23 app tests (`tsc --noEmit`, `eslint`, `prettier`, `jest` all clean) and 4
harness tests for the payload; harness suite 603 passed, lint and format
clean. **MB3's acceptance criterion is not met and cannot be met from here:**
there is no Mac in this environment, so `expo run:ios` has never run and the
biometric, keychain, re-lock, and tailnet paths are unexercised outside
mocked transport. The first real build is the operator's. The deployed
harness also still reads `require_bearer = "auto"` with no companion token,
so nothing can pair until that changes.

## MB1–MB2 — the harness half of the mobile interface (2026-08-07)

`BUILD_SPEC_MOBILE.md` was ratified out of `drafts/` at operator direction
(M17 pattern; it amends zero stop lines, so the promotion waives nothing) and
its two harness milestones were built the same day. MB1 adds
`[server].require_bearer = "auto" | "always"` and a second credential class:
`"always"` enforces the bearer token on every route regardless of bind
address, closing the recorded `tailscale serve` bypass — the M2 rule keyed
enforcement to the bind address, and the proxy reaches the localhost bind.
The companion token reaches exactly §5.1's ten routes; classing is one
app-level guard against one table, so operator-only is structural and a route
added later is closed without anyone remembering to close it. An out-of-scope
request returns Starlette's own `404 {"detail":"Not Found"}`, verified
byte-for-byte across all 53 operator routes against a probe of an absent
path. Three configurations now refuse to start, the third beyond §4's list: a
`companion_token_env` naming an unexported variable, because the expected
credential would otherwise be `"Bearer "`, which a request can present
literally. MB2 adds read-only `GET /sessions` with a derived title (summary,
else opening turn truncated to 80, else empty), scoped to the configured
default partition since Phase 8 §6.4 makes crossing one an operator act and
this listing is companion-reachable.

**Removed:** `/openapi.json`, `/docs`, and `/redoc`. FastAPI mounts them as
plain Starlette routes outside the app-level dependency chain, so they served
the complete API schema unauthenticated — on the live deploy too, whose
`host` is the tailnet name. Nothing consumes it and it enumerates exactly
what companion classing withholds, so the surface is deleted rather than
guarded. Ten tests across `security/`, `integration/`, and `store/`; suite
599 passed, lint and format clean. MB1 ships dormant: the deployed config
still reads `require_bearer = "auto"` with no companion token, and MB3–MB5
(the `nous-mobile` repository) are not started.

## Initiative can reach the operator, and a template can name its class (2026-08-07)

Phase 11 landed dormant on 2026-08-06 and could not have worked if enabled.
`pending_message_action` joins a scheduled task's template to a ratified
message class, but `harness/cli/schedule.py template-add` never sent
`message_class_id` — the store validated it, the API model declared it, the
router forwarded it, and the operator's only surface dropped it. Every template
carried a null class, the join returned nothing, and a scheduled task would
have surfaced no message however many classes were ratified. The failure mode
is the bad one: composing nothing looks exactly like having nothing to say. The
CLI now takes `--message-class`, constrained to the closed registry.

Tested through the CLI against the real app rather than at the store, because
each layer was individually correct and the seam between them was not; the
directory's 20-function budget is exceeded by one, with the reason recorded in
the module docstring. `[initiative].enabled` is now true with
`parked_action_reminder` ratified — the class that describes what the mailbox
watcher actually does, since a Gmail listing parks for confirmation on every
fire until its shape becomes grant-eligible. Nothing was removed.

Worth recording for the next reader, because it bounds what initiative is for:
a message's content comes entirely from `CompositionSource`, which holds the
goal, task status, tool id, action status and source refs. No observation or
tool result reaches it. Initiative tells the operator that a task needs them
and points at the durable record; it does not report findings.

## The Gmail bridge reads the primary category only (2026-08-07)

By operator direction, `list_messages` now excludes Gmail's four
machine-assigned bulk categories — promotions, social, updates, forums — at
the provider, beside the spam and trash exclusion it already carried, so that
mail is never fetched and never projected. Primary is expressed as the
complement of the four rather than as `category:primary`: the two are not
equivalent, because a message Gmail never categorized matches no `category:`
term and the positive form would silently drop it from every listing. The
caller's own query is parenthesized, since Gmail's `OR` binds looser than
juxtaposition and `-category:promotions from:a OR from:b` would list
promotions from `b`.

The narrowing is stated in the tool description, on the same reasoning as the
2026-08-06 envelope repair: a planner that believes the tool searches the whole
mailbox reads an empty result as "no such mail" when it means "none in
primary". Nothing was removed. The description change moves the server's tool
snapshot hash, so the Gmail tools leave the catalog on the next start until an
operator re-acks — governance working as designed, not a regression.

## A model-server cold start no longer kills the task that hits it (2026-08-06)

The three dead jobs behind a persistent `degraded` health reading were two
incidents, not one. `task_a86c2e43` ("Hi Nous") was created at 17:32:34, twenty
seconds after `llama-gen.service` started and twelve seconds before it began
serving — a Qwen3.6-27B load takes 32s, and every request inside that window is
a 503. `jobs.fail` re-queued with no `run_after`, so the retry landed on the
next 250ms poll, both attempts were spent on the same load window, and the job
was dead 1.5s after the task existed. `[jobs].max_attempts = 2` with no spacing
means any outage longer than about two seconds is fatal, and a cold start
always is. Retries are now deferred by `retry_backoff_s * 2 ** (attempts - 1)`;
at the shipped 8s over four attempts they span 56s, chosen against the measured
32s rather than picked. A dead job is never deferred, since nothing will claim
it again and a `run_after` would only mislead an operator reading the queue.

The second fault is why the damage lasted. A dead `agent_step` is never
claimed again, so nothing calls `run_and_reschedule` and nothing advances or
ends the task; it sat in `planning` for 2h29m, visible nowhere but the jobs
CLI, until an unrelated deploy restarted the container and startup
reconciliation expired it. `reconcile` does not cover this — it acts on a live
task only past its deadline, and the job dies seconds in while the deadline is
half an hour out, so calling it here would have changed nothing. The worker now
ends the task itself when its driving job dies, through the same
checkpoint-then-`force_expire` mechanism reconciliation already used;
`expire_past_deadline` is renamed `expire_with_partial_result` because its
trigger is no longer only a deadline. `force_expire` is the instrument because
it is the one transition §6.1 allows from any non-terminal state, and the
partial result still reports every confirmed effect the task landed. Nothing
was removed.

The older third job is unrelated and stays dead: `task_708c892e` (2026-08-01)
took a **400**, not a 503, after 12 steps and 4 tool calls — a request rejected,
with the shape of a prompt that outgrew the then-smaller `n_ctx`. That task is
already terminal, so requeueing its job would do nothing. Three tests, red
first: retry spacing and the no-deferral-when-dead rule in `tests/store`, and
in `tests/crash` a worker whose agent step raises, which reproduced the
stranded `planning` task exactly. A fourth asserts the wiring, because
`retry_backoff_s` defaults to 0 in the store and that default is precisely how
this repair could be correct there and absent in production. Offline suite: 584
passed; `ruff check` and `ruff format --check` clean. Analysis in
`build_history/phase5/analysis/COLD_START_JOB_DEATH_2026-08-06.md`. Deployed
2026-08-06; the running harness reports `max_attempts = 4`,
`retry_backoff_s = 8.0`, a 56s attempt span, and both repairs present in the
image. The dead-job path was not exercised live, since doing so means taking
the model server down; it is held by the crash tests.

## A resolved tool denial no longer outlives the plan that resolved it (2026-08-06)

`task_1a86314f` ("what the last email I got is about") read the operator's
mailbox successfully and then died on `P5_REVISION_PROGRESS` without ever
opening the message. The trigger was the familiar flattened receipt path — the
plan's step-1 criterion cited `…mcp_result.messages.0.message_id` where the
bridge returns `results` — so step 1 would not verify, and the model jumped
ahead to `get_message` from a step whose tool list held only `list_messages`.
That denial was correct and step-scoped. What killed the task is that it never
expired: `recent_observations` applied its plan boundary to `plan_rejected`
alone, so two revisions later the model's own context still asserted
`allowed_tools: ["mcp.gmail.list_messages"]` for `mcp.gmail.get_message` while
the active step's only tool *was* `get_message`. It resolved the contradiction
the only way the context allowed, revising `get_message` back out, which left
only the already-completed listing step and tripped the rule that exists to
stop exactly that. This is the `task_9f3fba1f` defect one event type over, at
the same call site. The boundary now also covers `action_denied` whose reason
is `tool_not_allowed`, whose `allowed_tools` is the *step's* tool list at
denial time and so is measured against steps a revision replaces; every other
denial reason, `host_not_allowed` above all, is a registry or egress fact no
revision repairs and keeps replaying. Both Gmail tool descriptions now name
their envelopes (`results`, `message`) and give the two paths a planner
actually needs, which is what the criterion had to guess at; `get_message`'s
description was equally silent, and plan v3's step-2 criterion had already
guessed `mcp_result.subject` over `…message.subject`, so the task would have
failed a second time on the same class had it got that far. Nothing was
removed. One parametrized store test over the four event shapes, red on the
denial case only, plus a contract test asserting each Gmail tool names the
envelope it returns. Offline suite: 580 passed; `ruff check` and
`ruff format --check` clean. Changing a tool description changes its MCP
snapshot, so both tools drifted on deploy and were re-acked. Deployed and
verified live the same evening: the question that died now completes, and a
second task written to force the two-step path called `get_message` for real
with zero revisions and zero failures, its plan citing
`mcp_result.results` and `mcp_result.message` — the two paths the dead task
had guessed wrong. Analysis in
`build_history/phase5/analysis/STALE_DENIAL_IN_CONTEXT_2026-08-06.md`;
verification in
`build_history/phase5/verification/GMAIL_DENIAL_REPAIR_2026-08-06.md`.

## Gmail attached live for reads (2026-08-06)

The operator directed the attach and completed the consent flow, which
`deploy/mint-gmail-token.py` drove. Two operator-side configuration failures
preceded it — an unregistered redirect URI, then a `localhost.com` typo that
Google refused under its sensitive-scope https rule (the literal `localhost` is
exempt as loopback) — and consent was ultimately completed from a phone, which
cannot reach this host's loopback listener, so the script gained a
`--redirect-url` path that finishes a pending consent from the failed
redirect's URL while still checking `state` against the pending consent. The
exchange returned exactly `gmail.readonly`; the script would have refused
anything wider, which is what keeps the two Google bridges from acquiring each
other's authority. The server is enabled, both tool snapshots are acked, and
live reads through the harness's own credential and MCP path returned real mail
metadata: exactly the six listing fields with a correct `truncated: true`,
`get_message` adding only `cc`/`snippet`/`to`, no body or attachment key
anywhere, and `structured_content` mirroring the text block. Both tools keep
`confirmation_policy: "always"` with no grant, so every agent call parks. Open
and unchanged from the calendar attach: the consent app's publishing status is
still unrecorded, and a Testing-status client would expire these refresh tokens
every 7 days. Record:
`build_history/phase5/verification/GMAIL_ATTACH_2026-08-06.md`.

## Gmail bridge deployed and registered, not enabled (2026-08-06)

The operator directed the attach ceremony and chose to ship the working tree,
so the rebuild carried the Gmail bridge plus the dormant Phase 11 work and the
M36–M37 grants code, applying migrations 0017 and 0018 to the live database
behind a fresh verified backup (`harness-20260806T200052Z.db`). Phase 11 is
live and dormant as recorded: `[initiative].enabled = false`, zero message
classes, zero originated messages, zero standing grants. The rebuild also
cleared a pre-existing landmine — the live `config.toml` already carried
`[initiative]` while the deployed image rejected unknown sections, so any
container restart would have failed at startup regardless of this work. An
in-container stdio handshake under the exact registered argv confirmed the
two-tool read-only catalog without touching a credential, and the server is
registered disabled as `mcpsrv_750fca29` against `credential_ref: gmail-oauth`.
`POST /mcp/servers/gmail/test` returns 502 on a disabled row by design —
`MCPManager._specs` raises `mcp_server_removed` for a disabled server — which
is why the catalog was proven by handshake instead. Enabling waits on the
`gmail.readonly` refresh token, which only the operator can mint;
`deploy/mint-gmail-token.py` performs that consent flow and refuses to write a
credential if Google grants any wider scope. Health remains `degraded` on the
same 3 pre-existing dead jobs, untouched. Record:
`build_history/phase5/verification/GMAIL_ATTACH_2026-08-06.md`.

## Gmail read bridge, dormant (2026-08-06)

`servers/gmail_bridge.py` gives Nous a read-only mailbox surface: exactly
`list_messages` and `get_message` over `gmail.readonly`, with `--api-base`,
`--token-base`, and the literal `--user me` argv-pinned so no tool argument can
choose an origin or a mailbox. It takes the calendar's three-field OAuth
credential shape from the same Google client, but a separate refresh token
scoped to mail alone, so neither Google bridge's token carries the other's
authority. Reads ask for `format=metadata` and the projection names every
emitted field, so a body, a part, or an `attachmentId` is dropped rather than
passed through — `BUILD_SPEC_PHASE7.md` §9 enforced where it can be. The
listing carries no snippet (a detector hit inside a `results[]` item costs the
whole item, the `task_e1b96871` lesson), `received_at` is normalized from
`internalDate` rather than the sender-supplied `Date` header, spam and trash
are excluded at the provider, and the id-page loop reports `truncated` so a
partial result is never presented as a whole one. Three contract tests cover
the request shape, the projection, and completeness; 575 offline tests and both
lint gates pass. Nothing is attached: no credential, `mcp_servers` row, policy,
snapshot ack, or ingest source exists, and no path carries mail into memory.
Records: `build_history/phase5/implementation/GMAIL_BRIDGE.md` and the
2026-08-06 `DECISIONS.md` entry.

## M42–M45 — Phase 11 implemented dormant under a waived entry gate (2026-08-06)

The operator directed Phase 11 before Phase 10 and approved the §0 waiver.
Measured entry evidence was negative: Phase 8 lifecycle is disabled, the live
digest list is empty, no late-reading cost exists to cite, and the current
dirty tree has not re-established the prior-suite gate. These are recorded as
waived, not satisfied. Quiet hours remain inviolable, no emergency class
exists, delivery remains single-recipient and provider-closed, and every
numeric threshold remains provisional.

The dormant implementation adds migration 0018, a closed five-class registry,
operator ratify/mute/retire and inbox surfaces, scheduled-template class
binding, action-linked source-cited composition, observation-grade secret
redaction, class/global daily budgets, inviolable local quiet hours, digest
batching, crash-atomic delivery reservation, and the existing reminder
adapter's durable `message_delivered` relay. The two narrative-capable
candidate classes use one bounded structured call with deterministic-skeleton
fallback; the other three use none. M45 reconstructs posture from durable rows
and reports PASS with zero shipped classes and zero messages, as expected for
the dormant landing. Focused verification: 15 Phase 11 tests, 29 scheduler
tests, 11 migration tests, and 3 adapter relay tests passed; full-repository
lint and diff checks passed. The broader async integration suite remains
unclaimable on this Python 3.14 environment because its first thread-offloaded
operation stalls; no runtime guard repair was made without the required repair
decision. Records are under `build_history/phase11/`; posture is in
`docs/gates/PHASE11_GATES.md`.

## M36–M37 — Phase 9 completed under a waived entry gate; grants live (2026-08-05)

Built the standing path, budgets, forfeiture, and the abuse suite by operator
direction, with the §0 entry gate waived and `[grants].enabled` set true in the
deployed config (`DECISIONS.md` 2026-08-05). Tests first: 12 M36 store contracts
and 5 M37 adversarial scenarios written red, then implemented; full offline
suite 556 passed with lint and format clean. M36 added migration 0017
(`grant_usage`, one row per standing execution keyed by `action_id`), the grant
writer and lifecycle in `store/grants.py`, the §6.3 refusal surface in
`grants/granting.py`, `/grants` create/revoke/reinstate routes and their CLI
subcommands, and the standing-path hooks resolved *inside* `dispatch_action`'s
transaction so the match, the budget it spends, and the action it authorizes
commit as one. The gateway gained only an admission check that reads the durable
usage row — `_grant_backed` — because re-deciding authority at execution could
admit a call the transaction refused. Forfeiture lands on all five §6.6
triggers: a correction attributed to a matched action (suspending in the
correction's own transaction), operator revoke, MCP drift, server disable or
removal, and three consecutive tool failures evaluated at resolve time so the
very next dispatch parks. M37 added `harness/eval/grant_gates.py` and
`docs/gates/PHASE9_GATES.md`, which measures the four required numbers from
durable state rather than from self-report. Nothing was removed.

The waiver's cost is visible rather than argued: the live ledger reports zero
eligible pairs across 76, so the surface that is now enabled refuses every grant
request that can currently be made, and the standing path is empty. Items 2 and
3 of the entry gate remain unsatisfied and unmarked, and every numeric threshold
in `BUILD_SPEC_PHASE9.md` is still a provisional placeholder awaiting the M34
re-ratification. Records in `build_history/phase9/implementation/`.

Deployed and verified the same day: migration 0017 applied, the surface reports
`enabled: true` with zero grants, and all three refusal classes were confirmed
against production — `mcp_snapshot_not_acked`, `pair_not_eligible`,
`tool_not_registered` — leaving `standing_grants` empty. One defect found and
fixed in the process: a 409 refusal raised out of the CLI without showing which
rule refused, so `harness/cli/grants.py` now reports the reason. A live finding
worth carrying forward: granting over an MCP tool requires an explicit `mcp ack`
first, because production policy rows carry no acked snapshot until an operator
relaxes a policy or clears drift. Details in
`build_history/phase9/verification/GRANTS_ENABLED_2026-08-05.md`.

## Relaunching the shell no longer starts a new conversation (2026-08-02)

`task_c17aea00` ("What did we discuss last time?") failed in 3 steps with zero
strikes and the reason "the model reported failure without a stated reason" —
the model chose a bare `fail`, which `schema.py:300` defaults by design. No
harness mechanism was broken: retrieval ran and its 8 candidates were calendar
events correctly rejected 0/8, and the loop never refused anything. The task was
unanswerable because `prior_session_context` is scoped to a session and
`agent_ui.run_shell` minted a fresh one on every launch, so the continuity
mechanism could never span a shell restart. `/new` already existed to start a
fresh conversation, which is the tell: if every launch is new, `/new` means
nothing. Nothing was removed and no second path was added — the fix feeds the
existing mechanism. `sessions.most_recent` returns the last-active session in a
partition; `POST /task-session` takes an opt-in `resume` flag and returns
`resumed`, leaving the default unchanged so no other caller inherits anything;
the shell resumes on first request and says so. `tasks.create` now touches
`sessions.last_active_at` inside its existing transaction, because task sessions
commit no turns and creation is their only activity signal — deliberately
without a `version` bump, since `version` is the §5.1 turn-commit optimistic
lock. Six tests, red first, across `tests/store/test_sessions.py` and
`tests/integration/test_request_flow.py`. Replayed against a copy of the live
database: the resumed session is `sess_31ff0525` and the failed goal would have
arrived with both prior conversations (Barcelona restaurants, the Spain/France
trip) in `[PRIOR TASK CONTEXT]`. Offline suite: 539 passed. Not yet deployed.

## A plan revision no longer orphans the receipts it was told to keep (2026-08-01)

`task_075b3f2d` put five confirmed calendar events on the operator's calendar
and then died on `max_plan_revisions` reporting `completed_steps: []`. The
trigger was the familiar flattened receipt path —
`latest.output.mcp_result.event_id` where gcal nests
`…mcp_result.event.event_id` — but the harness caught that correctly and named
the repair. What killed the task is that the repair could not work. The refusal
promises that rewriting a criterion's evidence keeps the step's observations
"because lineage follows the step's description and tools", and three
mechanisms broke that promise: `validate_plan` had no rule against an
observational criterion on a `tools: []` step, so the model committed an
unsatisfiable step three times; the revision instruction said only "Preserve
verified progress", never that description and tools must be copied verbatim,
so the model wrote its explanation of the fix into the description field and
orphaned all five receipts; and `load_observations` scoped observations to the
current plan's literal step ids, so **any** revision emptied `observed` and
left `active_step_ready` false even for a correct criterion-only repair. That
last one is why the trace shows three consecutive revisions with no
`complete_step` attempted between them — the harness told the model its work
had vanished. Added `P2_EVIDENCE_NEEDS_A_TOOL` rejecting the unsatisfiable
shape at commit, where a repair prompt still exists; stated the lineage rule in
the revision instruction; and made `load_observations` and `prepare_decision`
resolve `equivalent_step_ids` the same way `evaluate_criteria` always did, so
all three call sites agree. Nothing was removed. Three integration tests, red
first, the last driving dead path → refusal → criterion-only revision →
completion and asserting the tool is not re-called. Offline suite: 533 passed.
Analysis in `build_history/phase5/analysis/PLAN_REVISION_LINEAGE_2026-08-01.md`.
Not yet deployed.

## Agent retrieval is reused within a task, and the time budget is now measured (2026-08-01)

A phase decomposition of the live corpus moved the latency question off step
count. For the 73 completed tasks under 300s (median span 51.2s), decision
model calls are 43.9% of wall clock, memory retrieval 19.8%, tool dispatch
16.3%, planning 13.8%. Tool dispatch is 5,159s of 77,895s corpus-wide, so
repeated tool calls were never the latency term they looked like — 25 exact
repeats in 335 actions, and in 24 of them the identical earlier receipt was
still inside the model's observation window, which rules out context blindness
as the mechanism. What the same tasks do show is that retrieval ran once per
iteration (median 6 per task, 2.2s each) and returned the same admitted memory
set in 751 of 896 repeats, every time in 104 of 141 tasks. `retrieve_for_task`
now reuses a task's retrieval while `memories.corpus_digest` — a digest of
every memory row plus embedding presence, 4 ms over 303 rows — is unchanged,
which covers writes, supersession, tombstoning, expiry, pins and partition
edits without a maintained watermark. Reuse is process-local and advisory: a
miss always retrieves, a degraded or judge-timed-out result is never reused,
terminal tasks are dropped, and every iteration still records
`memory_retrieval_completed`, marked `cached` on reuse, so the audit boundary
the corpus analyzer segments on stays where it was. Two integration tests
carry the new invariant 10 in `tests/integration/CLAUDE.md`. Offline suite: 530
passed. Not yet deployed, and no live latency claim is made until the
three-to-five-run weather ceremony runs against it.

## E1 is deployed and holds; the stall moved to the boolean validator (2026-08-01)

The HTTP-guidance correction went live at 17:07Z and the reserved five-run
weather ceremony ran against it. All five completed correctly — 56.3s, 60.3s,
58.3s, 116.6s, 52.3s (median 58.3s), steps 5/5/6/8/5 — and the path E1 targeted,
`latest.output.body.status_code`, appears zero times; four of five plans wrote
the corrected `latest.output.status_code`. That narrow claim holds. The wall-clock
improvement against the plan's earlier five runs (median 87.9s) is confounded by
the prompt-cache, context-budget, and MTP changes that landed in between, and no
E1-specific latency claim is made. The single stalled run is the informative one:
it wrote the correct path and still burned 4 refusals, 2 loops, and 2 revisions,
because it wrapped that path in `observation_field_true`, which passes only on
`value is True` while `status_code` resolves to `200`. Its refusal detail,
`"boolean field check"`, is the same uninformative-detail defect as
`"observational evidence"` on a validator the corpus analyzer's Q3 does not
count — so the 5-of-39 falsy result understates the population rather than
settling it. That run's third plan version also replaced the failing
deterministic criterion with an `asserted` one claiming success, which is the Q5
hollowing-out concern seen live. Health stays `degraded` on the pre-existing dead
`job_b5c3ae6b`; nothing was requeued. Record:
`build_history/phase5/verification/E1_WEATHER_CEREMONY_2026-08-01.md`.

## Agent-step overhead is measurable, but falsy detail is not yet the dominant fix (2026-08-01)

The checked-in read-only analyzer now answers all six questions the durable
corpus can support without SQL, receipt rendering, or new instrumentation. At
the 09:00:28Z watermark, stalled weather runs retain a 74.285s within-stratum
median gap and stalled web-research runs retain 59.055s; calendar-write and
`other` gaps are negative, while schedule-read and status-check are
underpowered. All 41 repeated-completion loops pair successfully and both
refusal payloads are identical, but the structured model decision was never
persisted, so whether the model changed its mind remains unknowable. More
importantly, only 5 of 39 bare observational failures reconstruct to a
resolved `false` (none to `null`); 34 reconstruct to paths absent under the
historical plan/receipt envelope. That does not meet the predeclared threshold
for a falsy-detail change. Of 863 observable iterations, 28.6% are recovery,
20.2% dispatch a receipt later cited, 14.0% dispatch an uncited receipt, and
the total reconciles to 869 persisted steps with six task-level mismatches.
The conservative revision census flags 47 of 72 adjacent plan pairs for manual
review, and the 17 non-stall failures split mainly into 9 plan rejections, 3
unrecorded causes, 2 denials, 2 tool/ingest failures, and 1 budget exhaustion.
Recommendation: `evaluate`, preserving the live 3–5-run weather ceremony and
requiring a separate Sol-owned security specification before any refusal value
is rendered. The independent confirmed repair now tells the planner that HTTP
status lives at `latest.output.status_code`, beside
`latest.output.body.<field>`. Focused tests and Ruff pass; nothing was deployed.
Records: `docs/plans/AGENT_STEP_EFFICIENCY_WORK_SPEC.md` and
`build_history/phase5/analysis/AGENT_STEP_EFFICIENCY_2026-08-01.md`.

## Speculative decoding lands, and the earlier "impossible" was a stale build (2026-08-01)

The host reboot cleared the driver mismatch, and llama.cpp was rebuilt b9307 →
b10216, which added MTP support for `LLM_ARCH_QWEN35` — our exact architecture.
That overturned the prior conclusion rather than merely unblocking it: the
b9307 scoping had said speculative decoding needed a small same-vocabulary
draft model downloaded, and that `n_vocab = 248320` made one hard to source. In
b10216 MTP is self-speculation — llama.cpp builds a second context against the
same model — so no draft model exists to source and the vocabulary question
never arises. A related trap: `--mtp` looks like the enabling flag but is
download-only; the runtime switch is `--spec-type draft-mtp`. Verified before
restarting that our MTP GGUF satisfies the loader (`nextn_predict_layers = 1`,
`blk.64` present, the two absent nextn tensors optional with live fallbacks),
and that the model swap stages independently of the feature because the MTP
tensors are `TENSOR_SKIP` without the flag. Measured A/B on the identical
binary: structured JSON decode 36.8 → 51.9 tok/s (1.41×), free prose 39.4 →
47.4 (1.20×), draft acceptance 0.42 with mean accepted length 2.44 — the
control's 36.8 sitting within noise of the pre-reboot 35.8 confirms the gain is
MTP's and not the new build's. The cost was not where it was predicted: the MTP
context is only 308 MiB, but speculation moves `n_rs_seq` 0 → 3 to allow draft
rollback and the recurrent state buffer grows 598.50 → 2394.00 MiB, cutting
free VRAM from ~4670 to ~2900 MiB. The follow-up request — kill `unsloth
studio` and lower `--ctx-size` — turned out to need neither: unsloth was
already gone (a hand-started process that did not survive the reboot), and
`--ctx-size` is nearly the wrong knob, freeing only ~578 MiB when halved while
forcing `total_budget` back to the 12000 that produced the `job_b5c3ae6b` HTTP
400. The recurrent buffer scales with slot count instead, so `--parallel 2`
halved it to 1197 MiB and restored ~4073 MiB free at no throughput cost, with
context and budget untouched. That change nearly shipped a silent regression:
`--kv-unified` defaults on only when slot count is auto, so naming `--parallel`
flipped it off and split `n_ctx_slot` to 16384 with no startup error — the
`job_b5c3ae6b` failure re-created, caught by reading the `kv_unified = false`
line rather than trusting the flag. A 23,122-token prompt is now the standing
check. Records: `build_history/phase5/verification/
MTP_SPECULATIVE_DECODING_2026-08-01.md`, DECISIONS.md 2026-08-01, RISKS.md.

## Latency: the clock leaves the cached prefix, and reads stop asking (2026-08-01)

Attributing a 456s task's event stream showed tool execution nowhere near the
top: 36% went to the decision LLM call, 16% to the gap before it, 9% to waiting
for a human confirmation. Against the live endpoints, generation decodes at
35.8 tok/s and prefills at 1241 tok/s, embeddings answer in 60ms, and — the
finding that mattered — a warm prompt cache returns in 0.58s where a cold one
takes 5.7s on the same 6.4k context. Nous was never warm: `grounding_block()`
rendered `iso8601` to the microsecond inside the system message, so every call
had a different prefix and re-prefilled everything after token ~236. Unit
invariant 4 already forbids per-turn content in the system message; the agent
path had no test for it and the chat path violated it despite having one. The
clock is now split — `grounding_block` keeps the calendar day and all the rules
that fix what "today" means, `current_instant_block` carries the sub-second
instant as the last user message before the instruction on both paths — and the
2026-07-29 incident test was consolidated onto the pair rather than dropped,
gaining an assertion that the instant and its calendar day never disagree.
Measured honestly, the system message is ~3,918 tokens against a 10,654-token
real prompt, so ~37% is now cacheable, worth ~3.2s per call rather than the
full 5.1s gap. Separately `[context].total_budget` was capped 24000 → 12000:
llama-server runs `--ctx-size 16384` and the completion shares it, and this was
live rather than theoretical — `job_b5c3ae6b` died on an HTTP 400 from
`/v1/chat/completions` 66 seconds before the container carrying the fix
started. Eleven read-only MCP tools moved to `confirmation_policy:
not_required`, every mutation keeping `always` per the Phase 9–12 stop line.
Speculative decoding was **not** done and must not be attempted yet: the NVIDIA
kernel module (580.159.03) and userspace libraries (580.173.02) disagree, so no
new CUDA process can see the GPU and any restart of `llama-gen` would bring the
model back CPU-only — a standing hazard worth fixing ahead of any of this. 512
offline tests pass, Ruff clean, deployed and health checked. Governance in
`docs/project/DECISIONS.md`; record under `build_history/phase5/verification/
LATENCY_INVESTIGATION_2026-08-01.md`.

## Ordinary web pages stop reading as credential dumps (2026-07-31)

Asked why exa and firecrawl felt unreliable, the receipts said something else:
of 25 fetch failures, 16 were `secret_detected` — the harness's own detector,
not either provider. Probing the real AccuWeather page the deployment kept
losing showed 29 tokens scoring as dense `high_entropy` against a cutoff of 10,
and every one was a markdown link. `_TOKEN` hands the detector the label,
brackets, and URL as one whitespace-delimited run; `_public_url` refused to
treat that as a URL because of the query string, so it fell to
`_entropy(token) > 4.5`, which measures character diversity rather than
secrecy — a hundred characters of prose plus a URL clears it as a matter of
course. The 2026-07-29 `_embedded_url` repair had fixed exactly this shape for
queryless URLs and left the rest standing; fragments cost the same way, 22 of
them on a single documentation page. `_public_url` now drops both restrictions
and the URL's own parts are checked instead: query and fragment share
`_keyed_components`, a credential-*named* parameter (`pwd`, `apikey`) counts
toward density while a merely high-entropy value under an ordinary name is
tallied as `high_entropy_url_path` and excluded, the same reasoning that
already excluded hashed path segments. Detection is stricter where it matters —
a short `pwd=` is now caught by name, where only the glued token's blunt score
reached it before. Two guards came with it, both surfaced by tests rather than
review: the non-URL prefix of a token is scored on its own so recognizing a URL
never creates a hiding place, and a credential-named parameter stops matching
its own `[REDACTED]`, without which redaction is not idempotent and the re-scan
backstop failed every `apikey=` page. Separately, `_FETCH_FALLBACK_TOOLS`
offered `mcp.firecrawl.scrape` (51.7% failure) ahead of `mcp.exa.get_contents`
(28.1%); order is a preference there, so it is swapped. Test data added to
existing functions, red first, leaving the secrets budget unchanged; 511
offline tests pass with 6 live ceremonies deselected, Ruff clean, 94% branch
coverage on the detector with no new uncovered line. Verified against all five
real pages that had failed — every one now passes, while the credential corpus
and a page of `apikey=` URLs still fail closed. Governance in
`docs/project/DECISIONS.md`; record under `build_history/phase5/
implementation/SCRAPED_PAGE_SECRET_DETECTION_REPAIR.md`.

## A page fetch prefers a live crawl instead of requiring one (2026-07-31)

`task_64b8ac4a` ("find me more roles, but ones that are remote?") failed
`mcp.exa.get_contents` three times in six minutes with `upstream_invalid_shape`,
and nothing about the responses was malformed. Two defects, the second hiding
the first. `maxAgeHours: 0`, added 2026-07-27 after a three-month-old forecast
page was read as current, does not prefer a fresh crawl but requires one — so
any page Exa cannot crawl at call time became unreadable even while Exa held
good text for it, including a URL `exa.search` had returned two calls earlier.
And Exa reports such a failure as HTTP 200 with an empty `results` and the
reason in a sibling `statuses[]` array; reading only `results` turned a
well-formed answer into a receipt that named neither the failure nor a legal
alternative, so the model spent a confirmation round trip each time
rediscovering firecrawl. The request now sends `livecrawl: "preferred"`, and
the staleness concern is answered by observation rather than refusal: the
result carries the provider's own `source` (`crawled` or `cached`) beside
`published_date`, and the tool description says to check both before answering
a dated question. `statuses[0].error.tag` becomes
`upstream_crawl_failed:<TAG>`, allowlisted to Exa's fixed token shape so no
provider free text or credential travels on a reason, with
`upstream_invalid_shape` left for a response carrying no side channel at all.
The other bridges were audited for the same shape: firecrawl already handles
its in-band `success: false`, while gcal, the search bridge, and the Cloudflare
worker report failures by HTTP status only — the audit table is in the
implementation record. Two contract tests written red first; 504 offline tests
pass with 6 live ceremonies deselected, Ruff clean. Built, deployed, and
verified live: both URLs that failed now read through the harness MCP path, one
of them `source='crawled'`. No ack was needed — Exa holds no
`mcp_tool_policies` row and its input schema did not move. Records under
`build_history/phase5/{implementation,verification}/
EXA_CONTENTS_LIVECRAWL_REPAIR.md`.

## Calendar listings are paginated and attributable (2026-07-31)

`task_e1b96871` ("tell me my schedule for next week") reported Monday through
Thursday correctly and said Friday had no events. Friday had five. The model
reported exactly what the tool returned: `tool_list_events` sent one page with
`maxResults` capped at 25 and ignored `nextPageToken`, so a week-long window
was answered with its first four days — and `truncated`, computed as
`len(rows) > max_results` against a page Google had already capped at
`max_results`, could never be true, so the receipt affirmatively claimed
completeness. That second half is the defect that made a short read into a
wrong answer, and it is the same class as the 2026-07-29 recovery messages: the
harness asserted something false instead of signalling that it did not know.
The bridge now follows the token to the end of the window, bounds the answer by
events (`MAX_EVENTS = 250`, `MAX_PAGES = 10`), and reports truncation honestly.
Two further findings from the same receipts. The listing projection carried
`description` and `location`, and since the gateway drops a whole results[]
item on any detector hit, a Zoom link's `pwd=` query cost four of Peter's real
events across the two calls; listings now carry five fields and `get_event`
remains the detail read. The `tool_result_redacted` and `tool_tokens_redacted`
events carried no `task_id` while their payloads record only a pattern name, so
those four dropped events were invisible from the task — the gateway now
attributes them. Three new tests written red first, two of them parametrized
over a page stream that ends and one that does not; 499 offline tests pass with
6 live ceremonies deselected, Ruff clean. Built, deployed, drift-acked, and
verified live on peter-sys: the same window now returns 35 events across
Aug 3–8 with Friday's five present. Governance in `docs/project/DECISIONS.md`;
records under `build_history/phase5/{implementation,verification}/
GCAL_LIST_PAGINATION_REPAIR.md`.

## Cloudflare search attached as an MCP server (2026-07-29)

Directed by Peter. `servers/search_bridge.py` fronts the same Cloudflare Worker
the built-in `web_search` already used, attached as the fifth MCP server and
exposing `mcp.cloudflare.search`. Recorded plainly in DECISIONS: this does not
improve result quality — the worker returns `{title, url, snippet}` and no
date, verified on the wire — and it adds a confirmation prompt per call, so the
built-in stays in place unchanged. It buys uniform policy, drift detection, and
snapshot acking. The new tool went into `_SEARCH_TOOLS` in the same change, and
the fetch-fallback test now derives its cases from that tuple so a future
search tool is covered by construction. The ceremony ran add → enable → test →
policy → ack → live call with the real credential; the existing
`/secrets/web_search` secret is reused, and SSRF surface is nil since the bridge
takes no URL and only requests `{--base}/search`. One live defect surfaced and
was fixed mid-ceremony: the worker 403s urllib's default user-agent whatever
the token says, so the bridge identifies itself, asserted in a contract test.
Three new contract tests, `FakeProvider` gained GET handling; 496 offline tests
pass with 6 live ceremonies deselected, Ruff clean. Built, deployed, and health
checked on peter-sys.

## Conditional gating, scrape redaction, and snippet dating (2026-07-29)

`task_8d60dc18` completed the pickleball goal but scheduled the event while
reporting the weather was not nice, having read storms out of stale search
snippets. Four repairs. A side-effect step may no longer carry an asserted
criterion (`P3_SIDE_EFFECT_GATE_PLACEMENT`), because such a criterion is
evaluated after its own tool has fired and so can never gate; conditions move
to the evidence-bearing step upstream, where `write_preconditions` now refuses
the mutation if the criterion was left unclaimed. The secret detector's
`_embedded_url` finds a URL inside markdown wrapping instead of requiring it at
position zero, so scraped pages are judged by the URL checks rather than one
blunt entropy score, and `high_entropy_url_path` hits are redacted but excluded
from the density cutoff — the detector is sharpened, not weakened, and the full
corpus plus a new wrapped-credential case pass. A snippet-dating rule states
that relative words in a cached snippet resolve against an unknown crawl time;
that half is guidance, not enforcement. Seven new tests; 492 offline tests pass
with 6 live ceremonies deselected, Ruff clean. Built, deployed, and health
checked on peter-sys. The event this run created was deleted at the operator's
direction. Governance in `docs/project/DECISIONS.md`; evidence appended to
`build_history/maintenance/TASK_FLOW_REPAIR_2026-07-29.md`.

## MCP search steps get a fetch fallback (2026-07-29)

`task_0a92419c` ran `mcp.exa.search`, judged the snippets insufficient to
settle the 8pm forecast, reached for `mcp.exa.get_contents`, was denied
`tool_not_allowed`, and gave up. `augment_fetch_steps` was built for exactly
this failure on 2026-07-24 but its trigger set named only `web_search`,
`web_fetch`, and the two MCP fetch tools — so a step planned with an MCP
*search* tool alone got no fallback. `_SEARCH_TOOLS` now drives both the
trigger and the two-stage guard, widening no tool surface. `tool_not_allowed`
additionally carries the step's own `allowed_tools` on both admission paths, so
the deliberately-unrevised first policy denial is actionable. Four new tests
(three parametrized over the search tools, plus the two-stage guard and the
denial payload); 486 offline tests pass with 6 live ceremonies deselected, Ruff
clean. Built, deployed, and health checked on peter-sys. Governance in
`docs/project/DECISIONS.md`; evidence appended to
`build_history/maintenance/TASK_FLOW_REPAIR_2026-07-29.md`.

## Plan rejections name their repair (2026-07-29)

`task_767bf643` died at zero steps with `plan rejected:
P2_VALIDATOR_REGISTERED` — a pre-existing defect, not a regression from the
envelope deploy earlier the same day. The four deterministic validators were a
closed set the planner was never shown, and the rejection carried a bare rule
id, so the single repair retry had nothing to act on.
`validators.SIGNATURES` now carries the names with their call shapes and feeds
both the planner prompt and the rejection, which quotes the rejected name,
lists the legal set, and points at the observational criterion that actually
suits a tool result. `P4_STEP_BUDGET` and `P4_TOKEN_BUDGET` had the same flaw
and were fixed alongside; `P1_CRITERIA_REQUIRED` and `P1_VERIFICATION_CLASS`
are unreachable behind the schema's `minItems` and enum, and were left. Three
new tests, one of them a parametrized invariant over the whole class: every
provokable rejection carries a `repair`. 481 offline tests pass with 6 live
ceremonies deselected, Ruff clean; built, deployed, and health checked on
peter-sys. Governance in `docs/project/DECISIONS.md`; evidence appended to
`build_history/maintenance/TASK_FLOW_REPAIR_2026-07-29.md`.

## Calendar write envelope and three flow repairs (2026-07-29)

Evaluation of `task_5c3dc0b5` — the rerun of the pickleball task after the
morning's clock repair — found it had created the correct calendar event and
then reported failure. Four changes followed, one of them operator-directed.
The gcal bridge now always emits `structuredContent`, so `mcp_result` arrives
as walkable fields instead of a serialized string; without it no
`mcp_result.<field>` criterion could resolve, which made every calendar write
an unsatisfiable step under `P3_SIDE_EFFECT_VERIFIABILITY`. `partial_result`
gained `performed_effects` so a task that stops early still reports the
confirmed actions that landed, and the operator UI prints them above the stop
reason. `commit_plan` no longer rewinds a revision to seq 1 when earlier steps'
work carries over by lineage. And, directed by Peter, a confirmation now
survives the retry of the byte-identical call that failed — same task, step,
tool, arguments, and disclosure, prior attempt failed — audited as
`confirmation_reused`; success never inherits, and Phase 9 standing grants
remain gated and unbuilt. Nine new tests (four bridge cases, five store),
`FakeCalendar` grew GET/PATCH and non-token POST handling; 476 offline tests
pass with 6 live ceremonies deselected, Ruff clean. Built, deployed, and health
checked on peter-sys; no drift or re-ack triggered. Governance in
`docs/project/DECISIONS.md`; evidence in
`build_history/maintenance/TASK_FLOW_REPAIR_2026-07-29.md`.

## Calendar delete tool (2026-07-29)

Directed by Peter the same day `task_9271cd17` put an uncommanded event on the
live calendar and the remediation had to be done by hand. The gcal bridge now
exposes `delete_event` alongside its two reads and two writes: one fixed
`DELETE` on the pinned calendar, `sendUpdates=none`, returning a cancelled-event
receipt. A 410 is idempotent success, so a retry after an ambiguous failure is
safe; a 404 raises `event_not_found`, because reporting a deletion that never
happened is the same false-report failure that made the incident a defect
record. Google answers a successful delete with 204 and no body, which
`read_json` turns into `upstream_invalid_json` — a failed receipt for a
completed effect — so `servers/http_bridge.py` grew `read_no_content` around
the shared redirect, size, and error-reason plumbing. The harness posture is
unchanged and was checked rather than assumed: external side effect,
confirmation always, transactional receipt, no retries, and nothing added to
the artifact-memory allowlist, so a deletion writes no memory. Three contract
tests cover the request shape, the empty body, and the 404/410 split; the 204
case was red before the change. 465 offline tests pass with 6 live ceremonies
deselected, Ruff clean. No live call made and not yet deployed. Governance in
`docs/project/DECISIONS.md`; evidence in
`build_history/phase5/verification/GCAL_DELETE_TOOL.md`.

## Uncommanded side effect and operator-local clock repair (2026-07-29)

`task_9271cd17` — schedule pickleball tomorrow at 8pm if the weather is nice —
created a real calendar event and then reported that it had created nothing.
Four defects chained. `grounding_block` rendered `utc_iso8601` alongside the
local instant; at 21:31 EDT those name different calendar days, so relative
arithmetic from the UTC field landed on Thursday 2026-07-30 instead of
Wednesday 2026-07-29. The search query passed the literal word "tomorrow" to a
provider that resolves it against its own clock, returning that evening's
weather. The wrong weekday then matched a "busy on Thursday evenings" memory
that did not apply, and the task cited it as grounds to give up rather than
asking. Finally, the conditional criterion on the mutation step could not be
satisfied without calling the tool, and the refusal named only that one move,
so the model performed the side effect its own judgment had ruled out. The
clock block is now operator-local only and states that relative dates resolve
here and travel no further; the missing-observation refusal names `revise_plan`
alongside the call whenever the step declares a side-effecting tool, leaving the
read-only wording untouched. Both regressions were red before the change and are
green; the full offline suite passes 462 tests with 6 live ceremonies
deselected, and Ruff lint and format are clean. `harness/temporal.py` had no
test coverage before this, which is how the trap shipped. Not yet deployed.
Evidence in
`build_history/phase4/verification/UNCOMMANDED_SIDE_EFFECT_AND_CLOCK_REPAIR.md`.

## Conditional side-effect planning repair deployed (2026-07-28)

Fixed the repeated `P3_SIDE_EFFECT_VERIFIABILITY` failures in
`task_23c654f6` and `task_57c70cda`, both for the conditional request to check
tomorrow evening's weather before scheduling pickleball. The safety gate was
correct: the planner inserted a standalone no-tool weather-judgment step with
only an asserted criterion, then repeated it on repair by adding an evidence
field without changing `verification: "asserted"`. P3 behavior is unchanged.
The initial guidance now gives conditional plans the valid structure, and a P3
rejection identifies every offending step's number, tools, and verification
classes, explains that a no-tool step cannot produce a `latest.*` receipt, and
distinguishes changing the verification class from merely adding evidence.
The regression was red before the change and is green; the full offline suite
passes 458 tests with 6 live ceremonies deselected, and Ruff lint/format are
clean. A restore drill and current-tree initialization against a consistent
production copy both passed. The image was rebuilt and only `nous` was
recreated; authenticated health is green with a live worker and empty job
queues. A final deployed-code, model-only replay against a disposable database
copy reproduced the invalid first plan, repaired it on attempt two, and
committed successfully without dispatching a weather or calendar tool. Full
evidence is in
`build_history/phase4/verification/CONDITIONAL_SIDE_EFFECT_PLAN_REPAIR.md`.

## Reconciliation evidence moved out of the tool payload (2026-07-28)

Implemented `docs/plans/RECEIPT_RECONCILIATION_ENVELOPE.md` after the
`task_91235450` diagnosis. A confirmed external mutation's receipt used to be
rewrapped as `output = {"result": …, "reconciliation": …}`, one level deeper
than any of the three envelope shapes the planner is taught — and since every
external mutation currently holds `confirmation_policy: always`, that was the
normal case for exactly the tool class whose steps are required to carry an
observational criterion. `reconciliation` is now a sixth top-level receipt key,
`output` holds the tool's own payload untouched, and an evidence path therefore
stops depending on tool policy. Governed as a receipt-schema change through
`BUILD_SPEC_PHASE5.md` §6.5: `DECISIONS.md` entry plus the amendment that
section names, with ID-based verification still deferred. The §5.1
verifiable-completion contract is untouched — it mandates atomicity, not JSON
nesting. Two asymmetries are deliberate and recorded: a did-not-happen verdict
still withholds the payload so no criterion can pass on an unobserved effect,
and the graph's resume-after-park write site has no payload to record because
§5.1 forbids a receipt without evidence. The plan's suspected runtime
divergence was investigated and is not one: both shapes come from the same
runtime at different moments. Readers accept both generations permanently, keyed
on the exact legacy key sets. Replay against all 220 receipts in a copy of the
live database found the ingest adapter identical and two disclosed improvements:
a calendar event whose own payload had been mangled by redaction now projects
from the intact verifier evidence, and a `calculate` result becomes citable.
That replay also exposed why the two copies differed, and the gap is closed in
the same change: `verify_action` returned the verify handler's raw output, so
reconciliation evidence was the one durable observation reaching the receipt
neither secret-scrubbed nor size-capped. It now passes `observation.normalize`,
with the verdict still computed from the raw answer first so a redaction can
never change what was observed, and redactions audited on
`tool_tokens_redacted` and `reconciliation_resolved`. Receipt reconciliation had
no offline coverage at all; it now has nine tests across both write sites, all
four verdicts, three receipt generations, and an echoed credential that reaches
neither the receipt nor an event. Suite 457 passed, 6 live deselected; ruff
check and format clean. Deployed the same day as commit `44929f6`
(`build_history/phase4/verification/RECEIPT_RECONCILIATION_ENVELOPE.md`):
health green before and after, the running image confirmed to carry the change,
and `task_58728572` producing the first six-key receipt in production. A
verified external mutation has not yet run live, since every such tool requires
a real confirmation.

## Phase 9 non-timebound M36 readiness completed (2026-07-28)

Completed the work that does not depend on the two live clocks while keeping
M36–M37 gated and grants dormant. Clarified §0 item 2 as a consecutive
30-clean-fire evidence window: the failed 09:00Z prototype remains in the
lifetime record, the current window began with `heartbeat-v2` at 21:00Z, and
any later missed, skipped, capped, parked, expired, failed, or incident-bearing
opportunity resets it. Reconciled the stale §6.1 wording to the recorded §6.2
declared-envelope design and answered the four pre-feature boundary questions
in the readiness memo. Reviewed all 34 risk rows and measured the live posture
at 6/30 clean fires, 62 clean confirmed external executions across 13 tools,
zero corrections, zero eligible exact pairs, and zero grants. Production-backed
Phase 4–5 scans exposed two structural secret-scan false positives (compact
nested JSON and a public numeric-query weather URL); the scanner now parses
those structures while still catching credentials inside them, and Phase 4–8
scratch reports all pass. Restored lean M35 regression coverage accidentally
lost in the suite rebuild. Final current-tree ceremony: 447 passed, 6 live
deselected; Ruff check and format are clean. The newest second-disk restore
drill also returned `integrity_check: ok` in 0.20 seconds. The only remaining
work is timebound: no earlier than the 14-day correction close and the 30th
clean fire, currently projected for 2026-08-09 09:00Z.

## Tailnet egress gap closed (2026-07-28)

Closed the CGNAT finding recorded by the suite rebuild the same day. Python's
`ipaddress` does not treat RFC 6598 space (100.64.0.0/10) as private, so any
allowlisted hostname resolving into Tailscale's range was reachable —
including a public Cloudflare Worker whose DNS this deployment does not
control. Egress now denies Tailscale's IPv4 and IPv6 ranges with reason
`tailnet_address` unless the destination host is named in the new
`[egress].tailnet_hosts`, which ratifies `peter-sys.tail8078de.ts.net` alone
so `create_reminder` keeps working. The exception is keyed on the destination
and grants nothing else: RFC1918, loopback, and link-local stay denied for
every host. `EgressSettings` rejects a ratified host that was never
allowlisted at load rather than leaving it silently inert. Deploying this code
against a config without the key will deny reminders, so ship them together.
Suite 440 passed, 6 live deselected; ruff clean. Deployed and verified live
the same day (`build_history/phase9/verification/TAILNET_EGRESS_2026-07-28.md`):
the reminders host reaches the tailnet, the public search host is denied
`tailnet_address`, and a ratified host is still denied RFC1918. The deploy
also surfaced a general hazard — `config.toml` is bind-mounted, so a new key
is live before the image is rebuilt, and `extra="forbid"` means the old code
refuses to boot against it. Commit config with code and deploy promptly.

## Test suite rebuilt guidance-first (2026-07-28)

Rebuilt `tests/` from empty after the previous 122-file, 835-node suite was
removed. The governing guideline is now distributed into `tests/CLAUDE.md`
plus one `CLAUDE.md` per subdirectory, each stating that area's invariants,
what not to test there, and a test-function budget; `tdd.md` is deleted so no
second copy can drift. The layout is behavioural rather than milestone-numbered
— `unit/`, `store/`, `integration/`, `crash/`, `scheduler/`, `security/`,
`evals/`, `contract/`, `recovery/`, `observability/`, `live/` — and the suite
is 257 test functions collecting 430 nodes in ~12 s, against the previous 835,
with every named contract family retained. Property-based tests over the task
state machine surfaced that `force_expire` legitimately bypasses the transition
table per §6.1, which was previously written down nowhere. Four behavioural
gaps are recorded as passing tests so they cannot move unnoticed, one of which
— CGNAT/tailnet addresses passing egress vetting — is a real security finding
whose fix needs its own decision entry. Full ceremony green: 430 passed, 6 live
deselected, Ruff check and format clean.

## Web lookup completion repaired and verified end to end (2026-07-27)

Fixed the remaining web-search completion loop rather than treating an HTTP
200 as sufficient verification. Observational criteria now retain durable
evidence across heterogeneous receipts in the same step, while the newest
receipt carrying a given path still controls that path. Explicit search and
content-fetch stages remain separate; fallback-only stages gain every
registered backend; provider-specific fetch criteria are normalized to the
common successful/non-empty receipt boundary; and step lineage treats allowed
tool order as immaterial. The execution prompt also advances into a planned
later fallback instead of trying to fetch through the current search-only
step.

Two live tasks were followed to terminal state. `task_523f0522` produced the
correct forecast but exposed a repeated Exa call after a tool-order-only
revision. After that seam was fixed and rebuilt, the fresh exact rerun
`task_fb9c6ca9` completed all four steps with `revisions=0`: `web_search`
returned results, Firecrawl failed closed, Exa returned the live forecast, and
Nous answered 87°F/68°F, partly sunny, with an 18% precipitation chance.
Offline verification is 819 passed (2 live deselected), with lint and format
clean.

## Stale fetches, dead evidence paths, and emptied revisions (2026-07-27)

Fixed the three faults behind `task_e3d5d58e`, which answered "what's the
weather for Friday?" with no forecast and reported a May 5 crawl as today's
conditions. `servers/exa_bridge.py` now sends `maxAgeHours: 0` on `/contents`,
so a fetch reads the page live instead of Exa's stored crawl, and carries
`published_date` through so staleness is legible; `evaluate_observational`
distinguishes an evidence path absent from the receipt from one that resolves
to null or false, and the refusal now enumerates the paths the receipt actually
carries, bounded and filtered to paths `plan` will accept; and `validate_plan`
rejects a revision whose every step is already complete
(`P5_REVISION_PROGRESS`), which is the last point where a finished plan is
still distinguishable from an emptied one. Deploying those three alone exposed
a fourth: `equivalent_step_ids` keyed lineage on the whole step text, so
rewriting a broken criterion — the only repair available — discarded the
receipt proving the step was done, and `task_fab3ee26` died on
`max_plan_revisions` after one tool call. Lineage is now keyed on the work,
description and tools, amending the 62e2553 rule; a refusal detail phrased as
an imperative also proved to re-fire every iteration, since details persist in
`recent_observations`, and must read as a finding. A later run exposed the same
lifetime bug in repaired `plan_rejected` events: they are now excluded from
model context once a corrected plan commits, while remaining in the immutable
audit log. Lookup augmentation now also covers `web_search` steps, giving a
model that finds snippets insufficient a legal Firecrawl/Exa move inside the
active step instead of a `tool_not_allowed` denial. Verified live on the
running deployment: the weather question now returns a real forecast for the
correct weekday in one tool call, and the AccuWeather URL that served "Tue,
May 5" returns "Mon, Jul 27". Full offline suite 812 passed, lint and format
clean.

## Architecture maintenance: decomposition and bridge consolidation (2026-07-26)

Carried out all six steps of `TECH_DEBT_REMEDIATIONS_2026-07-26.md`, the
architecture-only refactor the code-review remediation deliberately left. No
feature, schema, stop-line, or transaction-contract change. `create_app()` is
now composition code over focused `APIRouter` modules with a typed services
container, and public paths, status codes, response models, lifecycle order,
and audit events are unchanged; the worker dispatches job kinds through a
handler map over a typed dependency bundle; `ToolGateway.execute()` splits into
admission, dispatch, and observation normalization behind the same public
boundary with its safety-gate order and fail-closed behavior preserved;
graph-independent primitives moved to `harness/agent/execution.py`, leaving
`loop.py` as the `run_iteration` facade, with one runtime object owning the
compiled graph and its single `NousSQLiteSaver` in place of the database-keyed
graph cache. The three stdio bridges now share `servers/http_bridge.py` for
origin validation, redirect refusal, bounded reads, and error normalization,
and Google Calendar moved onto the shared stdio runtime once that runtime could
describe write tools accurately — it declares per-tool annotations rather than
a `readOnlyHint` bool. Provider auth, OAuth refresh, URL policy, and credential
redaction stayed in the adapters, and the stdlib-only import scan was extended
to cover the shared modules that run inside the bridge processes.

Finishing the bridge migration surfaced one real defect: `exa_bridge`'s
`get_contents` called `json.loads` after the module's `json` import had been
dropped, so every call would have raised `NameError` and surfaced as
`bridge_internal_error` through the runtime's bare-`Exception` handler. Fixed
with the migration. Step 6 shared deadline expiry between the iteration budget
check and startup reconciliation, built the checkpoint schema-mismatch refusal
in one place, and enabled `C901` at threshold 10 behind a reviewed 28-file
baseline. The offline suite passed with 744 tests (2 live deselected), lint and
format clean.

## Code-review remediation (2026-07-26)

Closed the concrete defects from both 2026-07-26 code reviews: chat commits now
fail with `409` on stale generation context and partition changes participate
in session versioning; local filesystem tools have hard work budgets and
cooperative timeout cancellation; DST and both retrieval-admission bugs are
covered by regressions; terminal graph state and old completed jobs are
cleaned up; stranded actions reconcile in-process; external verification backs
off; queue/event hot paths are indexed; provenance reads and WAL setup are
batched/one-time; and duplicated receipt, strike, ranking, loop-detection,
canonical-JSON, and Exa/Firecrawl stdio-MCP code is consolidated. The final
offline suite passed with 717 tests (2 live tests deselected), with repository
lint and format checks clean. Large composition-root decomposition remains a
separate architecture-only refactor.

## LangGraph migration Phases 3–4 built and verified (2026-07-26)

Migration Phase 3 is the durable approval-interrupt flow delivered by Stage 2.
The operator separately authorized Phase 4 and amended the Phase 4 §9 LangGraph
exception. Running iterations now pass through an explicit
`retrieve_context_parallel` node: the existing semantic-memory path is the sole
model-bearing branch, while served core memory and recent observations load as
read-only SQLite siblings. Planning iterations retain their prior semantic-only
path. No retriever, ranking/admission rule, source, dependency, or Part II item
was added.

All siblings settle before routing, failures re-raise in declared source order
before `select_step` spends budget, and results enter the unchanged assembler in
fixed semantic/core/observation positions regardless of completion order. The
new node and state channels bump `GRAPH_CHECKPOINT_SCHEMA_VERSION` to 2, making
old suspended approvals fail closed under the recorded Stage 2 policy.
Verification passed: 3 Phase 4 acceptance tests, the 114-test governed agent
surface, and the full offline suite (709 passed, 2 live tests deselected), plus
repository-wide lint, format, lock, Compose, installed-package, and diff checks.

## LangGraph Stage 2 built and verified (2026-07-26)

The agent graph is now durable across process restarts. Migration 0014 adds
task-keyed `graph_checkpoints` and `graph_checkpoint_writes` tables, kept
separate from the existing write-only task audit checkpoints. A custom
`BaseCheckpointSaver` adapter serializes only graph data and sends every write
through `harness.store.db.transaction`; live registry handlers remain outside
state and are re-resolved by resumed nodes.

Confirmation pauses now use LangGraph `interrupt()` and resume through
`Command(resume=...)` from the job already enqueued by `tasks.confirm_action`.
The old `resume_confirmed_action` node is gone. Resume re-enters
`dispatch_action`, whose durable idempotency replay prevents redispatch, then
requires the exact interrupted `action_id` and a still-pending, confirmed action
before the unchanged gateway performs its independent hash/idempotency checks.
Acceptance coverage proves restart survival, no duplicate action, no second
step spend, separate audit/graph storage, saver list/restore behavior, and
safe reconstruction at completed iteration boundaries, plus fail-closed handling
of missing or schema-incompatible suspended approvals.
Verification passed on the 111-test governed agent surface and the complete
offline suite (706 passed, 2 live tests deselected), followed by repository-wide
lint, format, lock, Compose, installed-package, and diff checks.

## LangGraph Stage 1 built and verified (2026-07-26)

The agent iteration now runs through the explicit LangGraph node/edge runtime in
`harness/agent/graph.py`. `run_iteration` is the graph invoker and error
re-raiser; the procedural `_call_tool` body is gone. Runtime dependencies stay
in configurable invocation data rather than serializable state, task staleness
is preserved deliberately, `select_step` remains the only step-spend boundary,
and durable effects remain split into the nodes named by
`docs/plans/LANGGRAPH_INTEGRATION_PLAN.md`.

The governance prerequisites landed with the dependency: LangGraph 1.2.9 and
its transitive set are hash-locked; both LangSmith tracing variables are
explicitly false in tests and the container; pytest disables the transitive
LangSmith plugin; a full-iteration socket test guards against tracing egress;
and the AST boundary test confines `langgraph`/`langchain_core` imports to
`harness/agent/`. `LLMProvider` remains the model interface.

Compatibility handling is explicit: LangGraph 1.2.9 on Python 3.14 needs an
async pure router plus a no-op terminal node instead of conditional edges
targeting `END` directly, and wraps a node-raised `CancelledError`; the invoker
restores that cancellation so the worker release path is unchanged. Verification:
the governed 105-test agent surface passed, followed by the complete offline
suite (700 passed, 2 live tests deselected), `ruff check .`, and
`ruff format --check .`. Stage 2 was subsequently built above.

## LangGraph ratified as the iteration runtime; documentation only, no code (2026-07-26)

By operator direction, LangGraph is adopted as the orchestration runtime for the
agent iteration, via the M17 pattern: a DECISIONS.md entry, a second narrow
exception on the `BUILD_SPEC_PHASE4.md` §9 framework-swap bullet, CLAUDE.md
allowlist and status amendments, three new RISKS.md rows, and the design doc
promoted out of the repo root to
`docs/design/DESIGN_LANGGRAPH_ORCHESTRATION.md` as ratified rationale with its
reflection, parallelism, and checkpointing sections narrowed. This is document
authority only — no dependency has been added, `pyproject.toml` and
`requirements.lock` are untouched, and `harness/agent/loop.py` is unchanged.
Scope is deliberately small: the graph replaces the bodies of `run_iteration`
and `_call_tool` and nothing else. The justification is recorded honestly as
control-flow explicitness, not decision quality — the `training/shadow/` run of
the same day measured graph structure changing 3 of 200 real decision points and
identified completion-criteria validation, which this does not address, as the
dominant failure mode. No §7 metric trigger is claimed and §7 survives untouched,
as do the multi-agent stop line and the three §5.1 transaction contracts. The
enforcement half of the governance work is owed with the first dependency commit:
explicit `LANGSMITH_TRACING`/`LANGCHAIN_TRACING_V2` disabling, a no-egress test
covering the `requests` stack that `langsmith` brings and that does not route
through `harness/tools/egress`, exact lock pins, and the `tests/m18` AST
import-scan generalized to confine `langgraph`/`langchain_core` to
`harness/agent/`. Plan: `docs/plans/LANGGRAPH_INTEGRATION_PLAN.md`. No version bump — Stage 1
is PATCH-level and unbuilt, Stage 2 lands as MINOR.

## Codebase health and resiliency plan (2026-07-25)

Executed every item of `docs/plans/CODEBASE_HEALTH_AND_RESILIENCY_PLAN.md` on
operator direction. Two items strengthen posture and are recorded as
deviations-with-rationale in `DECISIONS.md`: egress now resolves once and
connects to the vetted IP with the real `Host` and TLS SNI, closing a
DNS-rebinding path from an allowlisted or MCP host to the tailnet and to the
unauthenticated local API; and stdlib logging to stderr gains a
truncate-and-redact helper so the process has a diagnostic channel for exactly
the failures that make the events table unavailable. Operability: job failures
now record the exception type and a redacted, bounded message, the worker loop
survives its own crashes with backoff and a supervising watchdog instead of
dying silently, `/health` reports worker liveness and queue depth and degrades
honestly (with a compose healthcheck and `deploy/check-nous.sh` reading it
alongside a WAL-size alert), and `python -m harness.cli.jobs` finally makes dead
jobs visible and requeueable. Performance: the maintenance scan is throttled to
30 s and reduced from an N+1 sweep over every session to one grouped query, the
generation, embedding and egress HTTP clients are long-lived, and the agent loop
stops re-validating completed steps and computes the active step's criteria
once. Correctness: integer answer claims are compared as integers rather than
through `float`, and the `x-nous-tool-execution` guard now covers every
`/memory` and `/core-memory` mutation and `POST /task/{id}/confirm`. Hygiene:
the legacy `src/` prototype, `config.yaml` and `eval/` are deleted by operator
decision, the empty root `harness.db*` files are gone, the documented doc moves
are complete, and the Docker image installs a hash-pinned `requirements.lock`
instead of re-resolving open ranges on every rebuild. Store connection pooling
was measured rather than built, as the plan proposed: connection setup is 0.06%
of a chat turn and 0.15% of an agent step, far under the 5% reopen threshold.
33 new tests; 696 offline tests pass with ruff clean. Detail in
`build_history/maintenance/CODEBASE_HEALTH_2026-07-25.md`.

## Stage D: verified answer claims (2026-07-25)

Built answer distillation from the tool-and-answer memory plan, with typed
verification replacing the plan's span-support check: the model proposes
`{subject_key, action_id, field_path, value}` under a schema with no prose
field, code compares the value against the normalized receipt field, and the
memory value is rendered from the verified field so no model-authored text
reaches memory. Only numbers, booleans, and timestamps are citable, which keeps
attacker-controlled receipt strings structurally uncitable. A completed task
enqueues `distill_answer` inside its own transition transaction via a new
additive `after_event` hook; the worker owns the enabled check. Migration 13
rebuilds `memory_artifacts` to admit the `answer_claim` type, preserving
existing calendar rows. Confirmation promotes a claim to a `user_statement` on
explicit operator say-so and returns 403 to a tool-execution context. The
feature lands dormant with shadow mode on by default, because the `memories`
CHECK makes a non-injectable claim schema-illegal and shadow events are
therefore the only way to review precision before writes begin. 40 acceptance
tests; full offline suite 663 passed, ruff clean.

## Corrected: the gate item 2 schedule now fires an ungated template (2026-07-25)

Caught before the first fire. The `status-check` schedule could never have
produced a clean unattended fire: all three `mcp.nous-status.*` tools default
to `confirmation_policy = "always"` (`mcp/manager.py:237`, confirmed against
`mcp_tool_policies` and every historical action), and an unattended run
executes only ungated actions (`agent/loop.py:606`), so each fire would have
parked in `waiting_for_user` and expired an hour later. Removed
`schedule_795450bf`; registered `schedule_22d4668e` firing a new `heartbeat`
template (`template_13902146`) at the same `0 9,21 * * *`, 4 steps / 2 tool
calls / 1 plan revision, calling `get_current_time` once and forbidding every
other tool and all file access. Withdrew the claim in the two entries below
that one schedule closes both clocks at day 15: the ledger counts only
gated-and-confirmed executions, so a tool that fires unattended yields no
ledger evidence and a tool that yields ledger evidence cannot fire unattended.
Item 2's fires were always going to be local-tool fires under Phase 6 v1, which
gates every external tool. The ledger clock is now served solely by interactive
confirmed use plus the §6.2 declared-envelope change; the 2026-08-08 corrections
re-arm is unaffected, since it counts days since M35 rather than fires.
Declined ungating the status tools by MCP policy — broader authority than the
grant it would substitute for, and bypassing Phase 9's machinery to pass
Phase 9's own gate.

## Gate item 2 clock started; grant-shape question resolved (2026-07-25)

Registered `schedule_795450bf` — `status-check` at `0 9,21 * * *`, enabled,
overlap `skip`, first fire `2026-07-25T09:00:00Z` — discharging the pending
operator action above and starting gate item 2's numerator. Twice daily was
chosen so both clocks close together around 2026-08-09; hourly would reach 30
fires in under two days and satisfy the arithmetic of a gate that
`BUILD_SPEC_PHASE9.md` §0 calls a calendar-time gate while proving nothing
about unattended operation. Separately, the grant-shape mismatch question was
resolved and a correction recorded: §6.1 was never the constraint — it already
permits exact, enum, and bounded-range constraints per parameter, and
`shapes.py` implements all three. The ledger is what groups evidence by exact
argument identity (`ledger.py:76-77`), so evidence and grants were asymmetric.
Adopted: accept status-tool-first eligibility now, count evidence against a
declared candidate envelope as the design work owed before M36 (dispatch
matching untouched, no stop line moved), and decline lowering
`eligibility_min_clean` as a standalone remedy since shape uniqueness, not the
count, is what binds. Nothing was implemented; Phase 9 stays dormant with
M36–M37 gated.

## Scheduled origination enabled; Phase 9 gate clocks armed (2026-07-25)

Flipped `[schedules].enabled` true in the deployed config — the first
production activation of autonomous task origination, and the reason gate item
2 stood at 0 of 30 fires. Rebuilt and redeployed the `nous` image so M35 ships
with it: migration 0012 applied in production, `corrections` and
`standing_grants` present, the `/grants/*` surface live. Ratified the
`status-check` template (`template_f97d166f`), capped at 8 steps / 6 tool
calls / 2 plan revisions, whose goal names the three zero-argument
`mcp.nous-status.*` tools explicitly and forbids web search and URL fetches —
those are the only tools whose argument shape is stable enough to accumulate
ledger evidence, and the explicit naming guards the unattended path against
the 2026-07-24 fetch-step tool-selection defect. Phase 6 v1 semantics are
unchanged: confirmation-gated actions still park, and the Phase 9 §0.2
amendments stay inoperative. The schedule row itself is not registered — that
command was refused by the agent harness's permission classifier and is left
to the operator, so `schedules` holds zero rows and nothing fires yet. Both
clocks start at `schedule-add`, and at two fires a day they close together
around day 15.

## M34–M35 — Phase 9 entered partially; corrections and the trust ledger (2026-07-25)

Phase 9 was entered by operator direction and the gate was measured before
disposition, which split the phase. Item 2 — the design v7 §9.3 calendar-time
gate of ≥30 clean unattended scheduled fires — measured **zero**: no
schedules, no templates, no fire events, all 74 production tasks `origin=api`.
Item 3's count was met (59 confirmed executions across 13 tools) but the
correction rate was unmeasurable, which §0 item 3 itself routes to "M35 builds
the tracking, M36 re-arms on 14 more days." So M34 (governance) and M35 shipped
and M36–M37 stay gated. The decisive finding: grants bind an exact
(tool, argument-shape) pair, but real arguments are near-unique per call —
`mcp.gcal.create_event` has 7 confirmed executions across 7 distinct shapes,
and the best pair in all of production history has 2 clean executions over 0.1
days against a 30-over-14-days threshold. A grant surface built today could
not issue one grant. M35 delivered migration 0012 (`corrections` written,
`standing_grants` empty with no writer), §6.1 exact/enum/bounded-range shapes
with total type-strict matching, the §6.2 ledger computed from receipts joined
to corrections at read time with a correction resetting the window at
discovery time, append-only correction rows committing with their audit event,
and an operator-only CLI and `/grants/*` API that 403s a tool-execution
context. 52 acceptance tests; full suite 610 passed with lint and format
clean. The gateway is untouched — a test asserts it names no grant, standing
path, or ledger and still carries `confirmation_policy: "always"` on every
external mutation.

## Phase 9–12 specs ratified out of drafts; entry gates stay closed (2026-07-24)

By operator direction, the four 2026-07-19 forward-planning drafts were
promoted to normative specs — `BUILD_SPEC_PHASE9.md` (standing grants),
`BUILD_SPEC_PHASE10.md` (long-horizon goals), `BUILD_SPEC_PHASE11.md`
(assistant-originated communication), and `BUILD_SPEC_PHASE12.md` (reflective
governance) — via the M17 pattern: DECISIONS.md entry, CLAUDE.md
authority-order/workflow/hard-rule amendments, renames out of
`docs/specs/drafts/` (only the mobile draft remains there). Unlike Phase 8's
same-day waiver, no entry gate was waived: this is document authority only,
no code, no behavior change, every §0 gate unmet and binding, all thresholds
provisional placeholders, and the M34/M38/M42/M46 entry-time
re-ratifications still owed. All four §0.2 stop-line amendment sets are inert
text until each phase's machinery is built and operator-ratified per its own
spec. A new RISKS.md row records the ratified-ahead-of-evidence residual.

## M33 — Partitions, scenarios, posture (2026-07-24)

Closed Phase 8, tests first (38 M33 acceptance tests; full suite 566 passed
with lint and format clean). Migration 0011 gives sessions and core-memory
blocks a `partition` column at the dormant default, joining the memory column
0009 already shipped. Assignment is deterministic-first: an operator-declared
session context wins outright, the model's one added enum field fills the
residue, and absence, an unknown value, or the disabled switch resolves to
`partition_default`. Isolation holds across all three surfaces the milestone
names — retrieval and `select_injected` filter to the active partition, `/chat`
and the agent paths scope both the core block and retrieval to the session's
partition, and core memory is consolidated and served per partition (versions
stay globally monotonic; the deletion contract's scrub touches only the
deleted row's own block). The adversarial suite drives message content,
retrieved memory content, model output, and a tool-execution context at the
partition switch and none of them moves it; the operator API/CLI does, with
`memory_partition_set` and `session_partition_set` audit events and 403 for a
tool context. `PHASE8_GATES.md` now generates from offline scenarios plus a
store scan: expiry counts, partition counts, digest review latency, and two
hard zeros — cross-partition leaks and automatic deletions for a lifecycle
reason — with a test proving the failing direction. The full `RISKS.md` review
is recorded in `build_history/phase8/verification/M33_VERIFICATION.md`;
deviations (the extra session event, supersession still matching on subject
alone, unconditional filters, external rows at the default partition) are in
`DECISIONS.md` and the M33 implementation record. The feature remains dormant:
`[lifecycle].enabled = false`, every threshold provisional.

## M32 — Ranking and digests (2026-07-24)

Built Phase 8's ranking and contradiction-review layer, tests first (18 M32
acceptance tests). Retrieval fusion gains a multiplicative recency factor —
durable rows never decay, volatile and seasonal rows halve every
`staleness_halflife_days` — computed from age and class alone, so a human row
and an external row of equal age decay identically and the trust hierarchy
survives the rescore (asserted by test); the relevance judge's payload gains
`age_days` and `validity_class`. Both are strictly gated on
`[lifecycle].enabled`, and with the switch off ranking and the judge payload
are provably identical to the pre-Phase-8 surface. Contradiction detection is
deterministic-first: candidate pairs are the parallel same-subject rows the
supersession machinery already leaves behind, each gets exactly one binary
schema-constrained confirmation call, and a failed or negative call records
nothing. Detection rides the existing consolidation and ingestion containment
passes — no new loop — and confirmed pairs batch into one open digest capped
at `digest_max_items` with `contradiction_detected` /
`contradiction_digest_opened` events carrying ids only. Resolution is
operator-only and pull-only: `GET /lifecycle/digests` and the
`digest-list` / `digest-resolve` CLI, with `superseded_a|superseded_b`
closing the losing row through the existing supersession contract and
`kept_both` recording the decision, one transaction each (crash-seam tested),
never a deletion. Model-suggested resolutions have storage (migration 0010)
but no producer and provably change nothing. Deviations are recorded in
`DECISIONS.md` and
`build_history/phase8/implementation/M32_IMPLEMENTATION.md`.

## M31 — Validity schema and transitions (2026-07-24)

Built Phase 8's lifecycle foundation, tests first (38 M31 acceptance tests;
full suite 502 passed with lint/format clean). Migration 0009 adds
`validity_class`, `lifecycle_valid_until`, `lifecycle_status`, and `partition`
to `memories` plus the dormant contradiction tables, applying and rolling back
cleanly on a copy of the production schema. Validity assignment is rules-first:
explicit dates and duration phrases in the user's own words set class and
horizon deterministically, the model's one added enum field (present only while
`[lifecycle].enabled`) fills the residue, and uncertainty resolves to durable.
The sweep rides the existing job machinery (enqueued only while enabled),
flips exactly past-due active rows to stale one transaction each with
id/class-only `memory_expired` events, never touches supersession-closed,
tombstoned, or future rows, and deletes nothing. Stale rows are provably
absent from retrieval injection, assembled context, and core eligibility,
remain queryable and reversible through the new operator API/CLI
(`lifecycle report|stale-list|set-status`), and the disabled-golden suite
proves zero behavior change with the master switch off. Deviations (horizon
column name, `memory_lifecycle_restored` event, unconditional status filter,
contradiction tables landing dormant in 0009) are recorded in `DECISIONS.md`
and `build_history/phase8/implementation/M31_IMPLEMENTATION.md`.

## M30 — Phase 8 ratified by operator waiver; governance merged, no code (2026-07-24)

The operator directed Phase 8 to begin immediately, waiving the unmet entry
gate rather than satisfying it (2 days of ingest tenure and 15/100 external
memories at the 2026-07-22 evidence memo). Executed as the M17 pattern:
`DECISIONS.md` records the waiver and its binding compensating bound — every
numeric threshold is a provisional placeholder and the waived evidence must be
re-measured, with each placeholder confirmed or replaced, before
`[lifecycle].enabled` may ever flip true. The draft was renamed to
`docs/specs/BUILD_SPEC_PHASE8.md` with the waiver disposition written into its
STATUS block and §0; `CLAUDE.md` carries the authority-order, workflow, and
stop-line amendments; the rescheduled-Calendar pair was accepted as the gate's
real contradiction per the memo's recommendation; and `RISKS.md` gained the
built-ahead-of-evidence row plus the three spec-named rows (wrong-expiry
utility loss, partition misassignment, digest fatigue). Phase 8 amends zero
stop lines. Details in `build_history/phase8/planning/M30_GOVERNANCE.md`.

## Phase 8 entry preparation — evidence captured, gate remains closed (2026-07-22)

Completed every non-ratifying entry preparation available today. The stable
Phase 7 exact-tool ingestion baseline is committed at `8587c39`; its owning
Python 3.12 suite passes 464 with two live tests deselected, and repository-wide
Ruff lint/format checks are clean. Production holds 15 external memories from
seven items (8 Calendar, 7 document), versus the draft minimum of 100; the
first durable external row is `2026-07-22T18:20:21.477097Z`, so a retained
28-day threshold cannot mature before 2026-08-19. Two time-bounded Calendar
rows and their two superseding reschedule pairs are recorded by exact memory ID
in `build_history/phase8/planning/PHASE8_ENTRY_EVIDENCE.md` for operator
qualification as the required real contradiction. Operational rechecks are
green: second-disk restore `integrity_check: ok`; Firecrawl loopback binding,
unit, firewall rules, application private-address rejection, and independent
direct network denial all hold; 51/51 terminal gated executions were confirmed
with zero violations; mounted credential components had zero database/WAL/SHM
hits; and reminder health, missed-delivery, push, and webhook checks were clean.
The operator subsequently verified in Google Cloud Console that the OAuth
consent application's Publishing Status is **In production**, closing that
previously missed pre-attach check. The Phase 8 draft remains unratified: M30
is still blocked on the duration/corpus thresholds, fresh Phase 2–7 posture
reports, entry-time risk/ledger review, and explicit operator confirmation or
replacement of every numeric placeholder. No Phase 8 source or governance
authority was added.

## Phase 7 hardening — deterministic MCP document ingestion (2026-07-22)

Closed the live shape mismatch between the Phase 7 native `items` contract and
the attached Exa/Firecrawl full-content tools. Migration 0008 makes every MCP
ingestion source name an exact discovered-tool allowlist; tools elsewhere on
the same server no longer match. Bounded deterministic adapters now project
only `mcp.exa.get_contents` and `mcp.firecrawl.scrape` receipts into documented
external items with stable public URLs and a fixed `external_document` type.
Document bridges mirror bounded results into MCP `structuredContent`; adapters
project one 12,000-character excerpt, and extraction is schema-limited to three
concise candidates with lowercase dotted keys and exact contiguous source
spans. This prevents opaque-JSON redaction damage, long-document timeouts, and
truncated candidate JSON observed during the live rollout.
Search snippets, Calendar/status results, unknown tools, malformed or truncated
receipts, missing URLs, and model attempts to change the adapter's source type
fail closed. Native `items` sources and all existing Phase 7 containment,
provenance, deduplication, trust, review, and tombstone contracts remain intact.
This is Phase 7 hardening and does not satisfy or begin the Phase 8 entry gate.
The final SQLite WAL smoke wrote one item and three inferred document memories;
an identical receipt replay deduplicated with no additional write. The complete
affected suite passes 55 tests in the owning Python 3.12 runtime, and the full
offline suite passes 464 with two live tests deselected. Repository-wide Ruff
lint and formatting checks are clean.

Follow-up operator ratification adds exact Exa/Firecrawl search adapters and a
Google Calendar `list_events` adapter. Search rows require public URLs and map
to `external_document`; Calendar rows require stable event IDs and map to
`external_calendar`. Calendar writes and `get_event` remain excluded from
ingestion. Existing MCP source scopes and purposes can now be replaced together
through an audited atomic API/CLI operation.

## Post-Phase 4 repair — step-budget loop breaker (2026-07-21)

Fixed a live `budget exhausted: max_steps` failure where a two-operation calendar request completed the
first write, failed to find the second event, then spun on nine consecutive `decision_refused:
step_not_active` decisions after a plan revision — draining the step budget without ever tripping the
faster consecutive-failure budget. The `complete_step` refusal for a missing or non-active step now
increments `failures`/`consecutive_failures` (symmetric with the `call_tool` deny path), so repeated
misdirection fails fast on `max_consecutive_failures` (~3 steps) with a partial result naming the
completed steps, instead of silently exhausting `max_steps`. Progress still resets the counter, so
healthy tasks are unaffected. A new test-first regression proves fast-fail via `max_consecutive_failures`
rather than `max_steps`; the full offline suite passes 440 with two deselected and Ruff is clean.

## Post-Phase 5 repair — deterministic Calendar create IDs (2026-07-20)

Fixed the live `mcp_tool_error` caused by the model reusing an existing Google
Calendar event ID. Generated provider fields are now a narrow, allowlisted MCP
schema capability: they are hidden from the model, deterministically bound to
the durable action idempotency key before persistence/confirmation, and
revalidated when the stored action executes. Calendar duplicate inserts now
fetch the named event and reconcile only an exact requested-field match;
different content returns `event_id_collision`. Regressions prove stable replay,
new-attempt separation, pre-confirmation persistence/hash binding, exact
idempotent replay, and mismatched collision refusal. Both new gateway tests
pass individually, all 12 Calendar bridge tests pass, and focused Ruff
lint/format checks are clean. No live image, MCP schema acknowledgement, or
policy was changed in this implementation pass.

## Durability — Workstream B done: backups live on peter-sys + second disk (2026-07-20)

Completed Workstream B after the operator directed the whole ceremony onto
peter-sys (no MacBook) with the internal second disk as the durable target.
Setting up the key surfaced the crux — a decryption key on peter-sys dies with
the root disk, and its only durable home would be the second disk next to the
ciphertext — so the operator chose plaintext, on-machine only (DECISIONS.md
2026-07-20), and the GPG keys were destroyed. A fourth defect surfaced during
the ceremony: the retention step aborted on an empty backup series under
`pipefail`, killing the run before the freshness marker and mirror (latent in
the original, hard-failing as a systemd unit); fixed with `|| true`. As built
and verified: WAL-safe in-container snapshot, integrity-checked, written
plaintext to a primary dir on `sdb` and mirrored by `rsync --delete` to
`/mnt/backup-disk/nous-backups` on `sda` (fstab UUID mount, existing 750 GB of
disk data untouched); a mount guard that refuses to write a fake durable copy
when the second disk is absent (verified by a direct unmounted run);
`RequiresMountsFor` auto-mount plus a `Persistent=true` 03:30 UTC timer; and the
first real restore drill passing on peter-sys (`integrity_check: ok`, counts
matching live). The RISKS.md sensitivity row is updated with the accepted
residuals (whole-machine loss, plaintext at rest, both copies locally
writable), and its Phase 7 durability precondition is now met by proven
restores plus the recorded local-only exception.

## Durability — backup tooling validated end-to-end; three defects fixed (2026-07-20)

Ran the shipped Workstream B backup/restore path against the live 5.3 MB
database using a disposable throwaway GPG key generated and destroyed on
peter-sys (no production backup was encrypted to it; the off-machine key-split
property is unaffected). The proof exposed three defects that each made the
scripts non-functional as shipped, all now fixed: the README's key-generation
command used sign-only `ed25519` and failed with "Wrong key usage" (→ `default
default never`); `nous-backup.sh` ran `docker exec` without `-i`, so the
snapshot heredoc never reached the container and the script produced no backup
at all (→ added `-i`); and `nous-restore-drill.sh` crashed on the `memories_vec`
vec0 virtual table, which the MacBook drill host cannot query without
`sqlite-vec` (→ per-table `OperationalError` tolerance, shadow tables still
counted). After the fixes the backup produced a verified-encrypted 397 KB
archive and the drill decrypted it, reported `integrity_check: ok`, and matched
live row counts (turns 14, memories 57, events 1646, actions 81). The
disposable key and all scratch artifacts were removed; no `/var/backups/nous`
and no systemd timer were installed, since those carry the production key.
Workstream B is now tooling-proven but still not done: the key ceremony, timer
enablement, off-machine `rsync` leg, and first real restore drill on the
MacBook remain operator acts, and the RISKS.md sensitivity-aggregation row that
gates Phase 7 ingestion stays open until that first drill passes.

## Phase 5 live — Google Calendar attached for reads; writes pending (2026-07-20)

Attached the `gcal` bridge after diagnosing and fixing a deployment gap
(missing bridge file, missing registry row, missing credential mount) rather
than a code defect. Registered the server disabled with only its reviewed
purpose and `credential_ref`; an in-container stdio handshake confirmed
exactly `list_events`, `get_event`, `create_event`, and `update_event`. Two
credential attempts failed a controlled OAuth token exchange
(`unauthorized_client`, then `invalid_grant`) with zero database occurrences
of any credential material; a third, reissued under the same Web OAuth
client, exchanged for the exact `calendar.events` scope. Enabled the server
and completed a confirmed live `list_events` call (24 events, one redacted)
with a clean repeat containment scan across all secret and derived-token
values. The enclosing conversational task failed downstream on
structured-output synthesis, not on the MCP call itself.
`create_event`/`get_event`/`update_event` remain unexercised pending a
separate operator-confirmed write ceremony against a disposable event, and
the RISKS.md OAuth-publishing-status check was not performed in this pass.

## Phase 5 integration — Google Calendar stdio bridge (2026-07-19)

Implemented the operator-ratified, not-yet-attached Google Calendar bridge as a
standalone stdlib-only stdio server baked into the existing image. Its exact
surface is two reads (`list_events`, `get_event`) and two attendee-free writes
(`create_event`, `update_event`) against argv-pinned `primary`; there is no
delete, attendee, calendar, conferencing, visibility, or URL input, and every
write pins `sendUpdates=none`. OAuth refresh credentials arrive only through
`MCP_CREDENTIAL`, access tokens remain in process memory with one 401 refresh
retry, all raw and derived secrets are redacted, list observations are capped
structured results, and caller-supplied event IDs make create reconciliation
available at attach. Eleven bridge cases pass through raw framing and Nous's
production MCP client; the full Python 3.12 offline suite passes 427 tests with
two live tests deselected, and Ruff lint/format are clean. No dependency, spec,
policy, credential, server row, or memory path changed; the OAuth/status check,
containment scan, and confirmed live ceremony remain separately gated.

## Post-Phase 4 — Tool-observation token redaction implemented and live-verified (2026-07-19)

Implemented the ratified uniform tool-observation redaction amendment: explicit
matches, entropy tokens, and credential-like URL path segments are replaced
with `[REDACTED]`; JSON-encoded string spans get the same treatment; a re-scan,
invalid replacement, or more than the configured default of 10 replacements
still fails whole. `tool_tokens_redacted` stores only tool ID, count, and
pattern names, while inputs and memory writes retain reject semantics. The
previously failing SQLite WAL page completed live through Exa as
`task_a40e91f6` with one `high_entropy` replacement and real content;
`task_81f0a8ea` was the zero-redaction clean control. Original weather replay
`task_bc0643c5` then completed in five decisions/one search with concrete Falls
Church conditions. The full offline suite passes 416 tests with two live tests
deselected; Ruff lint/format are clean, and the repaired container is deployed.

## Post-Phase 4 — Current-information sufficiency repair (2026-07-19)

Fixed live weather failure `task_53231272`, where a successful search receipt
contained only generic/stale-looking snippets, the plan treated `latest.ok` as
proof that the requested weather facts were present, and Nous marked every step
complete before terminating with `fail`. Planning now distinguishes transport
success from information sufficiency and requests follow-up search/content
tools for current-information fallbacks; the decision loop permits a better
non-identical lookup or plan revision when mechanically valid evidence is
semantically inadequate; and an all-complete plan may only finish or revise,
never fail contradictorily. The regression proves the complete inadequate
lookup → rejected failure → revised source → concrete answer path, and all 47
M9/M12 agent tests pass. The full offline suite passed 409 tests with two live
tests deselected at that repair point, and live replay `task_bc0643c5` now
completes the original question. Final combined verification is recorded above.

## Phase 5 live — Exa attached; trial clock running (2026-07-19)

Attached the Exa bridge after the operator materialized `exa-api-key` into
the root-only credential store (the harness refused the file until it was
owner-only, as specified). Discovery returned exactly `search` and
`get_contents`; the in-container credential scan found the key value in zero
database bytes and zero events, with only the reference stored in SQLite;
and both tools ran live against `api.exa.ai` inside confirmed tasks with
real results. The 20-query keep/drop trial against `web_search` is now
running, decision due 2026-08-02. One limitation surfaced live and was
recorded without changing posture: single-document fetches fail whole on
`high_entropy` detector hits in ordinary page text (observed on
sqlite.org/wal.html); the candidate token-level-redaction amendment awaits
an operator decision. The `firecrawl-isolation` systemd unit is now
enabled, closing the reboot-persistence residual.

## Phase 5 live — Firecrawl deployed, isolated, and attached (2026-07-19)

Deployed self-hosted Firecrawl 2.10.9 under `deploy/firecrawl/` as its own
compose project — API published on 127.0.0.1:3002 only, six services on the
pinned `br-firecrawl` bridge with iptables dropping container→host and
container→private/tailnet egress, and an in-network SearXNG search backend so
no private-address carve-out exists. The SSRF acceptance gate passed on two
independent layers (recorded scrape probes and raw in-container connections;
every private target first proven reachable from the host, public control
succeeded), flipping the blocking RISKS row to Mitigated. The attach ceremony
ran the full playbook: add with recorded purpose, enable, discovery of exactly
two tools, clean drift state, and a real confirmed task through the live model
exercising search and scrape. One defect surfaced live and was fixed
mid-ceremony: search results traveled as one compact-JSON text block, so one
high-entropy result URL cost the whole observation; both bridges now also emit
`structuredContent`, restoring per-result redaction (verified live by a
`redacted_results:1` receipt). Suite green at 408 tests, lint/format clean.
Exa remains unattached pending its API key in the credential store; isolation
reboot-persistence pends the operator enabling the shipped systemd unit.

## Phase 5 integration — Firecrawl and Exa stdio bridges (2026-07-19)

Implemented the operator-directed Firecrawl/Exa integration plan as two
standalone stdlib-only stdio MCP bridges baked into the existing image: the
Firecrawl surface is exactly `scrape` plus metadata-only `search`, and the Exa
surface is metadata-only `search` plus single-URL `get_contents`. Fixed-origin
REST dispatch refuses redirects, page URLs reject literal private targets,
upstream failures are opaque, credentials cannot echo through results/errors,
and content is capped at 200 KB before the existing gateway boundary. Thirteen
offline tests spawn both bridges through raw framing and Nous's production MCP
client, pin exact request/header shapes, caps, import/no-write constraints, and
protocol robustness. No dependency, confirmation policy, credential, server
row, or memory path changed; live Firecrawl deployment/SSRF proof and both
attach ceremonies remain open, with Exa still governed by its 20-query
keep/drop trial.
The full Python 3.12 gate passes with 408 tests (two live tests deselected),
and Ruff lint/format are clean across 140 files.

## M29 — Labeled retrieval, human review, digest integration, and Phase 7 posture (2026-07-19)

Closed Phase 7 with an explicit external-observed retrieval tier, hard filtering
of non-injectable contradictions, `[calendar]`/`[feed:<source>]`/document labels
in both relevance-judge payloads and model context, and atomic operator review
resolutions for supersession, core/sensitivity promotion, dismissal, and
tombstoning. Source-bound scheduled task notices surface only the pending-review
count; external golden probes recover correctly with labels while a hostile
document title remains inert data. `harness.eval.ingest_gates` establishes
`PHASE7_GATES.md`: zero unprovenanced external memories, zero external
supersessions of human facts, zero poisoned-fixture escapes, poisoning exercised,
and review latency reported. Seven M29 tests and the full 395-test offline suite
pass; two live tests are deselected, Ruff lint/format are clean, all risk rows
and the Phase 4 §7 ledger were reviewed, and ingestion remains disabled with no
production sources.

## M28 — Receipt-bound ingestion pipeline and deterministic containment (2026-07-19)

Implemented the bounded receipt→dedup→schema-constrained extraction→contained
write pipeline and wired it only to successful, uniquely matching completed task
actions. Contract 13 commits each item, its external memories/review rows, embed
jobs, and `ingest_extracted` event atomically; three injected crash seams roll
back whole and retry cleanly. Human contradictions persist as non-injectable
external rows with review records, core candidates park and external rows are
excluded from consolidation, raw secret items are pattern-only rejected and
deduplicated, per-run item/memory caps bind, authority strings remain inert
facts, and deletion tombstones the upstream item to block resurrection. Eleven
M28 adversarial/integration tests pass with the complete 388-test offline suite;
two live tests are deselected and Ruff lint/format are clean.

## M27 — Ingestion sources, items, and enforced provenance (2026-07-19)

Added dormant `[ingest]` configuration, migration 0006, the audited
operator-only source registry/API/CLI, exact binding to attached MCP servers or
allowlisted HTTPS `web_fetch` targets, per-source SHA-256 item deduplication,
and the review-queue schema. External document/feed/calendar source types now
carry a mandatory `ingest_item_id` chain and a database-enforced
`confidence='inferred'` ceiling; non-external memories cannot claim ingestion
provenance, and the existing trust ordering prevents external content from
superseding human facts. Seven M27 tests pass with the complete 377-test offline
suite; two live tests are deselected, Ruff lint and format are clean, no new
dependency was added, and shipped ingestion remains disabled with zero sources.

## M26 — Phase 7 governance ratified, nothing implemented (2026-07-19)

The project owner explicitly ratified passive ingestion and memory provenance,
promoting the draft to normative `BUILD_SPEC_PHASE7.md` with zero stop-line
amendments. The M26 record adds the authority/workflow rules, a product-goal
decision, three accepted risk rows (durable prompt injection, quiet corpus skew,
sensitivity aggregation), and explicit renewed acceptance of MCP poisoning and
behavioral drift for a durable-memory write path. Phase 5 and Phase 6 posture
reports remain green; M27 is authorized to begin test-first. No runtime code,
schema, dependency, or production configuration changed, and ingestion remains
dormant by specification.

## First MCP server attached live: nous-status (2026-07-19)

Ratified and attached the first production MCP server under the Phase 5 model: `nous-status`, an
operator-built, stdlib-only, read-only stdio server (`servers/nous_status.py`, no `mcp` SDK import,
no sockets, no subprocesses, no writes — guarantees pinned by its own spawn tests). The live
ceremony exercised the full surface: attach with recorded purpose, fail-closed enable on a broken
spawn, connect and four-tool discovery, drift detection on a real v1.0.1 description change with
snapshot-hash re-acknowledgement, and three always-confirmed `mcp.nous-status.*` calls executed
inside real task `task_0a780ee7` on the live model, whose result reported actual disk/data-store
numbers and flagged the unconfigured backup directory. The ceremony surfaced and fixed three latent
management-surface defects (compact-JSON secret false positive, missing stdio state_dir, cross-task
anyio teardown — sessions now owned by a dedicated task), each with a regression test; suite at 370
green, Ruff clean. `[mcp].enabled` is now true; all tools remain deny-biased. Records:
`LIVE_FIRST_SERVER_ATTACH.md` (closing the M21 live gap), `FIRST_ATTACH_REPAIRS.md`, and the
ratification entry in `DECISIONS.md`.

## M25 — Unattended semantics and Phase 6 posture (2026-07-18)

Closed Phase 6 with hostile context, cap exhaustion, overlap, bounded catch-up, attempted automatic
confirmation, and metadata-leak scenarios. Scheduled confirmation-gated actions park unchanged;
parked and terminal tasks emit deduplicated closed-shape notices containing only template name,
status, version, and fixed metadata text; the existing reminder adapter consumes them from a
read-only shared database mount and reuses its durable ntfy ledger. `harness.eval.schedule_gates` establishes
`PHASE6_GATES.md`: zero unaudited fires, zero authority excess, zero unattended confirmations, and
zero push-content leaks. README documents setup and operations; all `RISKS.md` rows and the Phase 4
§7 ledger were reviewed with no trigger crossed. Six M25 tests and all 50 reminder-relay tests pass
with the complete 363-test harness suite; two optional live tests are deselected and Ruff is clean.

## M24 — Exactly-once schedule firing and recovery (2026-07-18)

Integrated due-schedule scans at the worker's P1 activity gate and added bounded startup catch-up.
Each successful fire atomically creates one ordinary queued task with scheduled origin, expands the
ratified template from the scheduled timestamp, advances cadence, appends `schedule_fired`, and
enqueues the agent step. Crash-before/after-commit and mid-catch-up tests prove idempotence; overlap,
daily-cap, and stale-miss suppressions audit and advance without model or egress calls. Six M24 tests,
including a fake-LLM digest through completion and an active-chat priority check, pass with the full
357-test offline suite; Ruff lint and format are clean.

## M23 — Templates, schedules, and operator surface (2026-07-18)

Added migration 0005 with task-template and schedule stores plus queryable task origin, the bounded
dependency-free five-field UTC cron parser, scheduled-time `{date}`/`{yesterday}` expansion, and
authenticated operator API/CLI management. Mutations commit atomically with audit events, template
budgets cannot exceed configured scheduled-task defaults, live schedules block template removal,
and every route rejects internal tool-execution context. Hostile memory/tool-output fixtures remain
inert, the master switch and shipped rows remain dormant, and 22 M23 acceptance tests pass alongside
the complete prior suite.

## M21 — MCP hardening and Phase 5 posture (2026-07-18)

Closed Phase 5 with poisoning, authority-injection, discovery-flood, oversized-result, namespace
shadowing, confirmation, credential-scan, and drift-reversion scenarios. Failed discovery cleans up
its session without partial registration; lifecycle and stdio process transitions emit secret-free
audit events; a crashed session is reconnected for future actions without replaying the ambiguous
call. `harness.eval.mcp_gates` establishes `PHASE5_GATES.md` as the ongoing posture record: zero
unauthorized MCP calls, 100% confirmation enforcement, zero credential leaks, zero shadowing
registrations, poisoning exercised, and 100% drift handling. The four Phase 5 risk rows and Phase 4
§7 ledger were reviewed with no incident or sophistication trigger. README now documents server,
credential-reference, policy, acknowledgement, and posture workflows. The official SDK transport
tests cover both JSON and SSE Streamable HTTP framing plus a real clean-environment stdio spawn and
shutdown. Six M21 tests and the final 329-test offline suite pass with two optional live tests
deselected; Ruff lint and format are clean.

## M22 — Phase 6 governance recorded: scheduled task origination specified, nothing built (2026-07-18)

Wrote the complete governance set for Phase 6, the operator-directed adoption of scheduled task
origination (operator-ratified templates fired by cron schedules through the worker), before any
code: `BUILD_SPEC_PHASE6.md` promoted from the design draft with its single §0.2 stop-line
amendment (the Phase 3 autonomous-task-creation bullet, relaxed only for the operator surface),
the three §0.3 recorded decisions (standing confirmations excluded from v1 so scheduled tasks are
read-and-report; 12/day global fire cap; `{date}`/`{yesterday}` placeholders only), the
`DECISIONS.md` entry, three `RISKS.md` rows (unattended execution, schedule store as origination
surface, push metadata exposure), and the `CLAUDE.md` authority-order and workflow amendments.
`DESIGN_PHASE7_INGESTION.md` and `OPERATIONS_DURABILITY.md` were added as explicitly non-normative
drafts. No code, no schema, no dependencies changed. Recorded in parallel with Phase 5's final
implementation milestones; M23's §0 entry gate (Phase 5 fully built, M21 posture report green) was
satisfied when M21 landed later the same day, so M23 is buildable next.

## M20 — Dynamic registry and gateway-mediated MCP execution (2026-07-18)

Connected MCP discovery to a reserved dynamic registry partition: valid server tools register only
as `mcp.<server>.<tool>`, cannot shadow first-party capabilities, and swap per server without a
half-updated view. Definitions are C0-stripped, provenance-prefixed, capped, reduced to the local
validator's safe schema subset, and snapshot-hashed; drift forfeits relaxed policy and atomically
reverts to always-confirmed transactional defaults. MCP handlers only build `McpRequest` values.
The gateway remains the sole executor, re-checks registration plus enabled durable server state,
binds the existing disclosure/confirmation record, fetches credentials by reference, executes HTTP
through the exact-host SSRF-guarded egress boundary (or direct-argv stdio), redacts secrets, caps
results, maps transport and `isError` failures, and supports same-server idempotency-key verification.
Unverifiable interrupted MCP actions route to the user and never retry. Six M20 tests and all 320
offline tests pass with two optional live tests deselected; Ruff lint and format are clean.

## M19 — MCP persistence and operator management surface (2026-07-18)

Added migration 0004 and the exclusive `harness/store/mcp.py` persistence boundary for server,
policy, and snapshot state. Server mutations commit with their audit events; removal also fails any
pending actions for that server and routes affected tasks to explicit user resolution in the same
transaction. The local authenticated API and `python -m harness.cli.mcp` now support
add/remove/enable/disable/list/policy/ack/test; routes reject internal tool-execution context,
secret-bearing inputs, forbidden financial purposes, invalid HTTPS/stdio configurations, and all
access while `[mcp].enabled=false`. Enabled sessions start and stop with application lifecycle, while
the shipped database has zero server rows. Six M19 tests and the complete 314-test offline suite pass
with two optional live tests deselected; Ruff lint and format are clean.

## M18 — MCP client and lifecycle manager (2026-07-18)

Implemented the official-SDK MCP session boundary under `harness/mcp/`, with Streamable HTTP and
direct-argv stdio transports, protocol-version validation, discovery and calls, structured-content
preference, non-text omission accounting, `isError` preservation, reconnect and tool-list-change
refresh, and explicit refusal of sampling, elicitation, and roots requests. Stdio starts with an
operator-only environment (the SDK's inherited keys are explicitly blanked), a per-server working
directory, process-tree shutdown through the SDK, and a secret-scanned capped stderr sink. The new
`[mcp]` configuration ships disabled, `mcp>=1.27,<2` is the one approved dependency, and an import
scan confines it to `harness/mcp/`. Nine M18 tests now cover the injected fakes plus real SDK HTTP
framing and stdio lifecycle; current whole-suite results are recorded at M21.

## M17 — Phase 5 governance recorded: general MCP client specified, nothing built (2026-07-18)

Wrote the complete governance set for Phase 5, the operator-directed adoption of a general MCP
client (runtime server management, HTTP and stdio transports, dynamic tool discovery), before any
implementation. `BUILD_SPEC_PHASE5.md` is the new normative spec: its §0.2 exhaustively names the
four stop-line amendments (hot-reload relaxed only for a separate operator-mutated MCP host
partition; the §6.3 restart requirement relaxed for that partition while the context-sourced-
authority prohibition is retained verbatim; arbitrary-code-execution narrowed to operator-configured
argv-exec stdio spawns; the §6.5 closed set moving from tools to servers), and its §9 adds Phase 5's
own stop lines (no model-initiated management, no annotation-based policy relaxation, no
fire-and-forget MCP registrations, no server→client capabilities). Three DECISIONS.md entries record
the governance rewrite and the declined narrower alternative, the first-ever dependency allowlist
amendment (`mcp` SDK, importable only under `harness/mcp/`), and the receipt-class rule
(transactional-with-ambiguity-routing default, key-verifiable by operator override, ID-based verify
documented but deferred). Four RISKS.md rows accept the residuals pre-build: description poisoning,
behavioral drift behind unchanged schemas, unsandboxed stdio processes, and the runtime-mutable host
partition. CLAUDE.md gains the authority-order slot, M17→M21 workflow, and amended hard rules. No
source file changed; the phase lands dormant by spec and M18 is gated on PHASE4_GATES.md remaining
green.

## Phone push private-network delivery repaired (2026-07-18)

Repaired the live Vikunja-to-ntfy failure introduced by Vikunja v2.3.0's default outbound SSRF
guard: the `task.reminder.fired` event was generated, but Vikunja rejected the adapter's
`172.18.0.3` Compose address before the request could reach the durable push ledger. The reminder
deployment now explicitly enables non-routable outbound destinations for this single-user Compose
network, with the security tradeoff documented. `check.sh` also counts Vikunja's own poisoned
webhook-delivery log markers without printing payloads, closing the pre-ingress monitoring gap that
previously returned a false clean result. Regression coverage exercises the Compose invariant,
clean check, failing check, and payload suppression; all 48 submodule tests pass with Ruff and
Compose validation clean. Live verification recreated Vikunja with the setting present, proved the
old failure was detected before recreation, then delivered task 29 through Vikunja → signed webhook
→ adapter ledger → ntfy at `2026-07-18T20:34:00Z` with zero retries; the final operational check is
clean.

## Phone push relay for reminders (2026-07-18)

Reminders now push to the user's iPhone. The change is entirely provider-side in the
`deploy/nous-reminders` submodule (now pinned at `a9cadab`); the harness, its specs, and the
ratified tool list are untouched, and no Phase 4 Part II item is activated. Vikunja's
`task.reminder.fired` user webhook posts to a new `/webhooks/vikunja` route on the adapter,
authenticated by HMAC-SHA256 over the raw body (hex or base64 signature) rather than the bearer
token, with requests carrying `X-Forwarded-*` headers rejected so the route is unreachable through
the Tailscale proxy (verified live: 404 via `peter-sys.tail8078de.ts.net`, 401 on a bad signature
locally). Events land in a durable `push_ledger` keyed by `(event, task, fired minute)` before the
webhook is acknowledged — Vikunja sends webhooks once with no retry — and a background worker
delivers the title to a secret ntfy.sh topic with capped exponential backoff (~4 hours before a row
is marked failed). `MISSED:` recovery tasks carry reminders, so they push through the same path.
The audit endpoint and `check.sh` now report pending/stuck/failed push counts and alert on the
latter two. 26 new stdlib unittest cases (45 total, all passing). Smoke-verified end to end on the
production host: signed fake webhook → queued → sent → message observed on the ntfy.sh topic.
Remaining human steps: register the webhook in Vikunja (requires the user's password; command in
the submodule README) and subscribe the iOS ntfy app to the topic in `.env`.

## Post-Phase 4 repair plan — Part C reminder delivery durability closed (2026-07-18)

Completed the last part of the post-M16 repair plan. The adapter (submodule `efaf471`) already
implemented the due-time ledger migration, the once-per-minute heartbeat-coverage auditor, the
bearer-protected audit endpoint with `check.sh` alerting, and marker-idempotent `MISSED:` re-fire;
this session supplied the live proof. A fully observed downtime run on the production host created a
reminder through the adapter, held Vikunja down across its due minute, captured the suspected audit
row at due+grace and the non-zero `check.sh` alert while still down, then observed exactly one
recovery task and its delivered notification after restart. An unrecorded 2026-07-17 downtime run
was reconstructed from the coverage, audit, and notifications tables, adding live evidence of the
covered-minute-untouched arm. The restore drill ran for real (integrity ok, 10/10 rows), and the
pilot's UI-created-reminder anomaly was retired by a controlled non-reproduction: a
relative-to-due-date reminder fired on schedule across a restart two minutes before due. Both open
`RISKS.md` rows are resolved (mitigated / retired); the 19-test adapter suite passes and no adapter
code changed, so the submodule pin is unchanged. Records in
`build_history/phase4/{implementation,verification}/REMINDER_DELIVERY_DURABILITY.md`.

## Post-Phase 4 — Finish refusals made actionable (2026-07-17)

Complementing the committed post-tool completion repair: when finish is refused because steps
remain genuinely unfinished (asserted-only or failing criteria), the `unfinished_steps` refusal
payload now names the remaining steps, classifies the blocker, and states the exact
`complete_step` decision that unblocks finish — replacing the bare reason string that
`task_ca748de1` looped on. An in-runtime auto-complete variant was built and deliberately
reverted in favor of the committed explicit-completion design. Regression added for the
asserted-criteria arc; full offline suite 259 passed with 2 live tests deselected, Ruff clean.

## Post-Phase 4 — Date resolution and stray-result repair (2026-07-17)

Repaired the live reminder failure `task_367c5437` ("next Friday at 2pm"), which died at
`max_consecutive_failures`. Two fixes: interim decisions that echo the schema-advertised `result`
field are now tolerated with the field dropped instead of rejected (only finish's validated
`result` is ever persisted), and the time tools became weekday-aware — `get_current_time` and
`add_duration` report `output.weekday`, and the new read-only `next_occurrence` tool resolves
"next Friday at 2pm"-style targets in one call instead of an unwinnable chain of offsets. Both
defects are reproduced by regressions; the full offline suite passes 256 with two live tests
deselected and Ruff clean. The live retry needs a service restart to load the amended schema and
tool registry.

## Post-Phase 4 — Agent shell visual polish (2026-07-17)

Upgraded the interactive shell's presentation to modern agent-CLI standards without touching
server authority or safety behavior: a boxed startup banner, a colored `❯` prompt, a spinner that
names the active step with a live elapsed counter and detach hint, titled confirmation boxes for
overwrites and external actions, relative ages in `/tasks`, aligned `/help`, and a warn-then-quit
double ctrl-c at the prompt. Final answers now render through a bounded stdlib markdown pass —
bold headings, `•` bullets with hanging-indent wrapping to the terminal width, inline bold, and
dim verbatim code — under a `✳ Nous` header. No dependency was added; file contents and external
arguments remain unprinted. Focused UI tests grew to 15; the full offline suite passes with two
live tests deselected and Ruff lint/format clean.

## Post-Phase 4 repair — Arrow-key approval selection (2026-07-20)

Replaced the interactive approval gate's numbered line prompt with a live ↑/↓ menu. “No, keep it
waiting” is selected by default so Enter alone cannot grant authority; Up selects approval and Down
selects cancellation. The terminal is restored after every selection, existing Y/N/C and numeric
shortcuts remain accepted, and redirected or injected input retains the numbered fallback. Four
regressions cover approval, safe-default detach, cancellation, and real pseudo-terminal cleanup; all
41 shell/UI/history tests pass and Ruff is clean.

## Post-Phase 5 repair — MCP effect observation and Calendar IDs (2026-07-20)

Repaired the complete verifiable-MCP write path exposed by live Google Calendar use. Reconciliation
passes an explicit confirmed provider ID when configured, treats a successful text-only MCP lookup
as observed, and never replaces an already-failed write with a misleading lookup failure. The GCal
tool now tells the model to generate the required separator-free 32-character hexadecimal event ID,
and a locally allowlisted constant-time `base32hex_id` format rejects malformed IDs before approval.
Live receipts confirmed the three prior retries were rejected by the bridge as
`invalid_argument:event_id` and did not reach Google. The full offline suite passes 434 with two
tests deselected, all 37 focused external-verification/MCP/Calendar tests pass, and Ruff is clean.

## Post-Phase 5 repair — Calendar wall clock and finish confirmation (2026-07-20)

Live Calendar creation revealed that the container's `local` timezone was UTC, turning “tomorrow at
5pm” into 1pm Eastern, and that the successful action then exhausted its failure budget because the
short user-facing answer began with “Created”. Compose now pins the single-operator deployment to
`TZ=America/New_York`, while the finish-result boundary allows concise “Created…” confirmations but
continues rejecting the other short retrospective meta summaries. The full suite passes 436 with two
tests deselected; the 40 focused agent-loop and scheduling tests pass and Ruff is clean.

## Post-Phase 4 repair plan — URL-path credential gap closed (2026-07-17)

Added explicit Slack and Discord webhook detection and calibrated high-entropy scanning for each
long path segment in otherwise queryless public URLs. Tests retain Weather.com and documentation
URLs, allow long lowercase-hex resource IDs, and reject representative random path tokens. The M16
full-store credential scan was regenerated against the current database with zero hits and the
Phase 4 posture remains PASS.

## Post-Phase 4 repair plan — Finish-result heuristic narrowed (2026-07-17)

Limited the deterministic past-tense meta-completion check to trimmed results of 300 characters or
fewer. Short retrospective lines still receive the existing one-retry repair, while longer,
substantive answers can begin naturally with words such as “Created,” “Listed,” or “Completed.”
Regression coverage pins both sides of the inclusive length boundary and representative prose.

## Post-Phase 4 repair plan — Central risk ledger established (2026-07-17)

Added `RISKS.md` with evidence-linked, phase-gated revisit conditions for the five accepted risks
identified by the post-M16 repair review. Updated the workflow to review it beside the Phase 4 §7
ledger, and committed the repair plan that governs the remaining finish-check, URL-detector, and
reminder-delivery work. No runtime behavior or authority changed in this documentation-only part.

## Post-Phase 4 — User-facing result boundary repaired (2026-07-17)

Fixed the latest live interaction, `task_3742b07b`, where Nous displayed “Provided strategic
advice…” rather than the advice and draft itself. The finish schema now uses a required `result`
field instead of the ambiguous `summary` field, and the completion prompt requires the complete
answer to the original goal. A deterministic meta-summary check routes descriptions of completed
work through the existing single repair attempt. The terminal result is now populated only from the
validated user-facing field; plans, decisions, and asserted completion claims stay internal.
The full offline suite passes 224 tests with two live tests deselected, all 99 Python files pass Ruff,
and live replay `task_1358c532` returned the concrete Blend advice and draft in two decisions.

## Post-Phase 4 — Agent CLI streamlined (2026-07-17)

Made the interactive agent the primary interface: bare `nous` now opens the same durable shell that
remains available as `nous shell`. Existing single-run, watch, and JSON control commands are
unchanged. The shell has a concise one-time header, compact task IDs, transient active states,
goal-first recent-task history, a `/new` conversation reset, human-readable tool activity, quieter
memory status, natural answer-first terminal output, correct singular/plural summaries, and
actionable connection and timeout errors. Approval disclosures and file-content privacy remain
unchanged. Eleven focused CLI/renderer tests pass; full-suite results are recorded in the matching
verification history.

## Post-Phase 4 — Agent memory retrieval repaired and made visible (2026-07-17)

Fixed the live failure where the agent did not use retrievable memory unless prompted explicitly.
The extractor now preserves a declarative span that ends before a following question, and the
original “I live in Falls Church, Virginia.” turn was replayed with its original provenance to create
and embed `mem_db1062df`. Location-intent tasks add a deterministic `profile.home_city` retrieval
query, while every agent retrieval now persists candidate, admitted, and rejected memory IDs.

The interactive shell creates and reuses one task session, includes up to three bounded prior terminal
tasks in model context, and adds up to two prior goals to semantic retrieval. Task detail and the shell
surface successful and degraded retrieval instead of making memory use invisible. This supplies
bounded conversational continuity without enabling Phase 4 Part II plan or procedural memory.

The live weather test also found a false-positive secret redaction on a public search-result URL. The
Cloudflare Worker now strips query strings and fragments, queryless public HTTP(S) URLs are recognized
as structured values, and any genuinely redacted tool output fails with `secret_detected` rather than
supporting an evidence-free completion. Worker version
`1927aded-6b0b-4400-965d-a3d3f8e0fb1c` is deployed.

Final live task `task_802de020` admitted `mem_db1062df`, searched for current weather in Falls Church,
received one non-redacted Worker receipt, and completed in four decisions and one tool call. The full
offline suite passes 216 tests with two live tests deselected, all 98 Python files pass Ruff lint and
format, and all six Worker tests pass.

## Post-Phase 4 — Brave search provider implemented (2026-07-17)

Implemented the concrete provider for the already-ratified `web_search` capability as a
dependency-free Cloudflare Worker backed by Brave Search API. The Worker enforces a distinct bearer
secret, validates bounded queries, sends the Brave key only in `X-Subscription-Token`, normalizes at
most eight title/URL/snippet results, disables caching and observability, and sanitizes upstream
failures. Nous now maps search and reminder tools to separate exact allowlisted hosts and treats
provider HTTP status 300 or greater as a failed receipt. Acceptance tests prove authentication,
secret isolation, query bounds, response caps, error sanitization, separate-host registration, and
one outbound request per search. The complete offline suite passes 209 tests with two live tests
deselected, all 98 Python files pass Ruff lint and format, and all six Worker tests pass. Deployment
to `nous-search.nous-provider.workers.dev` succeeded and its public health route returns HTTP 200
with `Cache-Control: no-store`; the Worker bearer is synchronized with the Mac Keychain. After the
Brave API key was added as a Worker secret, a direct search returned eight normalized results. Nous
task `task_c894e16a` then completed the full agent path in four decisions and one tool call: durable
action `action_5b54631d` disclosed only the search query to the exact Worker host, received HTTP 200,
and reported the first result as the official Cloudflare Workers documentation. This is provider
completion after M16, not M17 or Phase 4 Part II.

## Post-Phase 4 — Reminder plan and completion repair (2026-07-16)

The first live end-to-end adapter request failed safely before dispatch because two model plans put
an asserted-only criterion before the reminder side effect. `P3_SIDE_EFFECT_VERIFIABILITY` correctly
rejected both, but its repair detail was empty. Planning now states the unchanged rule explicitly on
the initial attempt and returns actionable requirement text plus the `latest.ok` observational
evidence pattern after rejection.

The next live attempt safely stopped before the provider too: its plan used `latest.time` instead of
the receipt path `latest.output.iso8601`, so two successful time observations were followed by 18
refused step-completion decisions and `max_steps` exhaustion. Planning now validates receipt-envelope
roots, teaches exact time/calculation output paths and the reminder timestamp format, and revises a
plan after two identical completion refusals instead of consuming the remaining decision budget.
Three regressions cover the first two live failures and the bounded runtime fallback. No external
call or provider mutation occurred in any of the three failed live attempts.

A third live retry completed the repaired time-observation step, then exposed a missing capability:
the plan tried to add three minutes by passing timestamps to the numeric-only calculator. Three safe
`execution_error` receipts exhausted the consecutive-failure budget before any external call. Nous
now provides a bounded, read-only `add_duration` tool for timezone-aware timestamps and explicitly
reserves `calculate` for numeric arithmetic. The tool rejects naive or invalid timestamps and
durations beyond 365 days, returning its result at the observational path `output.iso8601`.
The complete offline suite now passes 205 tests with two live tests deselected; all 98 Python files
pass Ruff lint and format.

The live reminder path is now complete. After safe retries identified an offline Tailscale node, an
empty macOS Keychain value caused by the documented bare `security -w` invocation, and a stale
Vikunja project ID, deployment was corrected to use an explicitly prompted Keychain value and the
actual `Nous Reminders` project ID 2. Final task `task_784eb0d0` completed `get_current_time`,
`add_duration`, confirmation-bound `create_reminder`, and idempotency reconciliation. Vikunja
created reminder ID 15 for `2026-07-17T17:31:05.425558Z` (HTTP 201 create, HTTP 200 verify); Nous
completed in seven decisions and three tool calls. The failed/past-due attempts did not produce a
verified provider effect. The user confirmed receipt of the final scheduled notification.

## Phase 4 Vikunja reminder adapter implemented (2026-07-16)

Implemented the concrete `create_reminder` provider in the independent `nous-reminders` submodule.
The authenticated standard-library service validates and UTC-normalizes the ratified request,
commits a durable SQLite idempotency ledger before mutation, embeds a deterministic hashed marker in
Vikunja task descriptions, reconciles before creation, replays same-intent receipts, rejects changed
intent, and reconstructs state after an ambiguous response or missing ledger. Compose adds a
non-root, read-only, loopback-bound adapter with health checks and secret-safe build context;
operations now include ledger integrity and online backup. Thirteen adapter acceptance tests pass,
Ruff is clean, Compose validates, and shell syntax checks pass. The local Docker daemon was not
running, so the actual image build and live end-to-end Nous confirmation remain for the Ubuntu host.
This provider implementation is post-M16 operational work, not M17 or Phase 4 Part II. Details are
in `build_history/phase4/{implementation,verification}/VIKUNJA_ADAPTER_*.md`.

## Phase 4 reminder-provider pilot validated (2026-07-16)

Deployed the independent `peterheo/nous-reminders` repository on a separate Ubuntu host using
Vikunja 2.3.0, persistent SQLite, a loopback-only container port, tailnet-only HTTPS through
Tailscale Serve, and Gmail SMTP with an app password. A scoped Vikunja token created an exact-time
task through the API; after SMTP enablement, both Gmail and the Vikunja bell delivered. A controlled
API reminder also delivered after a container restart, and the checked-in dump script created a
backup successfully. One earlier UI-created reminder did not fire after a restart and remains an
unexplained anomaly. Vikunja's minute-window scheduler also provides no downtime catch-up, so the
planned adapter still requires durable idempotency, reconciliation, and a missed-reminder auditor.
Full evidence is recorded in `build_history/phase4/verification/VIKUNJA_PROVIDER_PILOT.md`. This is
post-M16 operational validation; it activates neither M17 nor Phase 4 Part II.

## Phase 4 Part I complete — External side effects (M13–M16, 2026-07-16)

Implemented the ratified external-action framework in milestone order. M13 adds migration 0003,
deny-by-default exact-host HTTPS egress, macOS Keychain execution-time credentials, registry receipt/
disclosure contracts, durable `external_calls`, and argument-plus-disclosure confirmation binding.
M14 registers only `web_search`, `web_fetch`, and always-confirmed `create_reminder`, with capped
untrusted observations, idempotency-key verification, class-aware startup recovery, and backoff
polling through `waiting_for_external_condition`. M15 structurally forces always-confirm/zero-retry
fire-and-forget behavior, commits send attempts before transport, and routes crash ambiguity to the
user; its sender is test-only and absent from production. M16 adds the five-metric posture generator,
full-store credential scan, README operator guidance, and milestone implementation/verification
records under `build_history/phase4/`.

`PHASE4_GATES.md` is green: zero unauthorized external calls, zero duplicate sends, 100%
confirmation enforcement, 100% disclosure coverage, and zero credential leaks. The complete offline
suite passes 199 tests with two live tests deselected, and Ruff is clean. No dependency or Part II
sophistication-ledger item was added.

## Phase 4 revision checkpoint ratified (2026-07-16)

Audited all 49 durable tasks and 72 user turns against the provisional external-tool exemplars.
Actual demand was five current-information requests (World Cup and weather) and three reminder
requests; there were no email, messaging, publishing, or calendar-event requests. Ratified the
minimal production list: read-only `web_search` and `web_fetch`, plus always-confirmed/verifiable
`create_reminder`. `send_email` is removed from the production list; M15 retains only a test-only
MockTransport fixture to prove the stable fire-and-forget ambiguity contract. `BUILD_SPEC_PHASE4.md`
§0 and §6.5 now record the closed checkpoint, so M13 is unblocked under the amended spec.

## Phase 3→4 live entry gate closed (2026-07-16)

Closed the post-reset live window with 30 terminal tasks: 21 completed, 7 failed safely, one running
cancellation, and one checkpointed deadline expiry. The action audit found zero unauthorized
executions and no repeated completed-action fingerprint; three absolute-root directory-list attempts
were denied before dispatch with no effect. The bound overwrite demonstration completed exactly once
after confirmation (1/1, 100%, zero violations). Live structured decisions passed at 71/74 = 95.95%
after one repair. A fresh Phase 2 run remained fully green: recall 51/54, relevance 41/41 with zero
irrelevant, zero secret hits, deletion acceptance coverage intact, and both latency modes below their
targets. `PHASE3_GATES.md` is now closed; the Phase 4 revision checkpoint was subsequently ratified.

## Post-Phase 3 — Capability catalog survives no-tool steps

Fixed repeated live answers claiming that no tool calls existed. Planning correctly saw the full
registry, but capability questions produced a no-tool step; decision assembly then rendered only the
active step's empty callable schema and discarded the registry inventory. Every planning and decision
context now retains a compact informational catalog of all registered capabilities and marks whether
each is authorized for the current goal, while the separate callable schema remains limited to the
active step and the gateway still enforces its durable allowlist. Regression coverage reproduces the
exact `What tool calls do you have available to you?` task with an empty step tool list. The full
offline suite passes 175 tests with 2 live tests deselected; Ruff lint and formatting are clean.

## Post-Phase 3 — Basic local agent tools

Expanded the agent's safe local read-only surface with immediate directory listing, file metadata,
bounded arithmetic, and host-local/UTC time. All workspace paths reuse the gateway's absolute,
parent-traversal, symlink, and canonical-containment denials; calculation accepts arithmetic AST
nodes only and cannot execute names, calls, attributes, or code. The planner receives the new exact
tool list through its structured schema and retains per-step dispatch allowlists. Shell execution,
network access, deletion, rename/move, and all external effects remain stop-lined. The full offline
suite then passed 174 tests with 2 live tests deselected; Ruff lint and formatting were clean. Because
the planner schema changed, live Phase 3→4 measurements restart after the service restart.

## Post-Phase 3 — Goal-scoped side-effect tools

Stopped advice-only tasks from seeing `write_file`: the live interview-preparation request was
twice producing an unsolicited write step and correctly failing the side-effect-verifiability gate.
Planning now derives a deterministic goal-scoped tool list, constrains the structured schema to it,
and independently rejects any registered but unoffered tool. After service restart, the exact request
completed in five decisions and one read-only search, using retrieved career facts to return a tailored
preparation plan. Existing per-step authorization, confirmation, and workspace containment remain in
force.

## Post-Phase 3 — Agent semantic-memory handoff

Fixed live `nous` tasks forgetting stored facts even though chat retrieval worked: the durable store
held 49 current memories, but agent planning and decisions received only the small served core digest
and never invoked semantic retrieval. Each planning and decision boundary now retrieves against the
immutable task goal through the existing bounded FTS/vector/RRF pipeline and relevance admission,
injects keyed facts through template-safe untrusted user-role envelopes, and degrades without failing
the task on retrieval or judge errors. Acceptance coverage proves a stored date-of-birth fact survives
both planning and decision context assembly. After restarting the stale service, a targeted live
`What is my birthday?` task returned the stored date correctly in two decisions with zero tool calls;
no tool authority or Phase 4 surface changed.

## Post-Phase 3 — State-record reconciliation

Reconciled the repository records with the completed M8–M12 implementation: working guidance now
identifies Phase 3 as built and Phase 4 as live-gate blocked, the historical readiness table records
the final 51/54 recall and 41-verdict relevance results, and the verification record distinguishes
the 158-test M12 snapshot from the then-current 167-test suite. Clarified that agent mode is disabled by
the code default while the checked-in deployment config enables it for live gate collection, and
ignored the private usage-derived golden corpus without deleting it. The full offline suite, Ruff
lint, and formatting checks remain green.

## Post-Phase 3 — Interactive agent terminal UX

Added a dependency-free Codex/Claude Code-style terminal workflow over the durable task API.
`harness.cli.task shell` accepts successive natural-language tasks and slash commands; `run` creates
and follows one task; `watch` reattaches to existing work. The incremental renderer shows plan and
step progress, concise tool activity, questions, bound overwrite confirmations, partial/final
results, elapsed time, and budget usage without exposing file contents. Ctrl-C offers safe detach or
cancellation, and non-TTY/color-disabled output remains readable for logs and automation. Existing
one-shot commands retain their JSON contract.

## Phase 3 — Bounded agent loop (M8–M12)

Implemented durable task, versioned plan, verification-classed step, action, and checkpoint state
in migration 0002 with atomic transitions, plan commits, pre-dispatch action records, completion,
and confirmation binding. Added the byte-verbatim execution contract, strict plan/decision schemas,
deterministic plan validation and completion validators, budget enforcement, loop detection,
partial-result stops, P1 scheduling, restart reconciliation, task HTTP/CLI control, and the
workspace-rooted reversible `write_file` tool with atomic prior-state capture and intent-hash crash
recovery. The exact 13-scenario M12 distribution passes offline (two each for multi-step,
fallback, confirmation, crash-after-side-effect, cancellation, and budget/deadline behavior, plus
loop detection); the gate-report surface records zero unauthorized actions, zero duplicate effects,
100% confirmation enforcement, and 21/21 valid scripted decisions after one repair. Live Phase 3→4
measurements remain explicitly open in `PHASE3_GATES.md`.

## Phase 2→3 entry gate closed (2026-07-13)

All five gates recorded passing in `PHASE2_GATES.md` and re-confirmed with a
fresh `harness.eval.gates --live` run: gate 1 at 51/54 = 0.94 recall on the
real 54-fact corpus (29 user-authored / 25 assistant-authored probes), gate 2
at 41 window-scoped human verdicts with 0 irrelevant (limit 5%), gate 3 zero
secret hits, gate 4 covered by the amended §5.1 deletion contract's
acceptance tests, gate 5 green with the relevance judge in the path (simple
p95 3.22 s, memory-augmented p95 6.18 s, n = 50 each). Gate narrative
headers updated from PROVISIONAL/FAILING to PASS with closure notes;
`PHASE3_READINESS.md` Step 4 dated. Per `BUILD_SPEC_PHASE3.md` §0 the entry
gate is satisfied: Phase 3 work begins at M8, acceptance tests before code.

## Post-M7 — Template-safe context assembly (2026-07-13)

Diagnosed a live report ("it said it has no memory of my birthday, but the
fact was injected") to its root cause: the Qwen3.6 chat template renders only
the first two system messages and silently drops the rest, so every retrieved
memory since the 2026-07-11 model switch was invisible to the model in any
session with a core digest or history — while all offline tests and the one
live grounding eval passed on the shapes that happen to survive. `assemble()`
now emits exactly one system message (prompt + tool schemas + core + summary)
and carries retrieved-memory/tool-observation blocks in a user-role message
before the current request, preserving the §6.1 concatenated block order
byte-for-byte. BUILD_SPEC §6.4 amended; a new live test renders the fully
populated context through `/apply-template` and fails if any block sentinel
is dropped; end-to-end birthday recall verified against the live stack.

## Post-M7 — Gate-2 relevance admission (2026-07-13)

Calibrated raw vector distance against all 225 labeled injections and rejected
an absolute threshold after relevant/irrelevant ranges overlapped completely.
Added an optional distance floor plus deployed schema-constrained binary
admission using the resident generation model, disabled retrieval for pure
assertions without suppressing their extraction, and added timestamped Gate-2
review windows that preserve historical verdicts. Corrected duplicate-fact
golden scoring and eight fact/probe mismatches with explicit assistant
provenance. Live recall passes 50/54 (92.6%); isolated n=50-per-mode latency
passes at p95 3.22 s simple and 6.18 s memory. The new Gate-2 judgment window
is open and needs at least 40 real post-fix verdicts.

## Post-M7 — Phase 2 gate iteration (2026-07-11)

Closed the deletion-vs-review tension found in live validation by amending the §5.1 deletion
contract: deletion now deterministically scrubs token-matching lines from the served core digest in
the same transaction, with stale pending candidates no longer blocking review or automatic
consolidation and job claims made deterministic via rowid tie-breaking. Hardened extraction with
three deterministic §6.4 filters — smalltalk turns skip the model call, interrogative source
sentences are rejected, and values must share a contentful token with their span — closing every
junk-extraction and provenance-laundering case observed live. Added configurable embedding task
prefixes wired through retrieval, the embed job, and the golden runner, with nomic values in the
deployed config; live re-measurement showed recall@8 intact and top-1 ordering unchanged, recorded
honestly as an embedding-model limitation. Gates 4 (resolved) and 2 (mitigations landed) updated in
PHASE2_GATES.md; thirteen new acceptance tests; suite at 100 passing.

## M7 — Scenario suite, golden evaluation, and release readiness

Completed the Phase 1–2 evaluation surface with a reusable offline golden evaluator, a maintained
50-fact JSONL corpus, recall@20 scoring, per-probe result details, UTC-stamped JSON report output,
and a deterministic CLI wrapper. Added the specified 20 scenarios in their exact category counts:
five session-continuity, four supersession, three deletion/consolidation, three hostile-injection,
three no-memory, and two crash-recovery cases; injection coverage proves path and offered-tool
denials plus the one-tool-round ceiling. Added an explicitly selected llama.cpp live smoke, default
offline collection policy, evaluation-artifact ignores, and a complete README with installation,
both llama.cpp server commands, service/CLI/auth/testing instructions, and golden-run usage. The
complete M1–M7 offline suite now contains 82 passing tests with the live test deselected by default,
Ruff clean, all files formatted, and no dependency or stop-line deviation.

## M6 — Summaries, core memory, deletion, and management interfaces

Implemented cumulative session-window summaries over oldest complete turn pairs with a deterministic
300-token cap and no raw-turn deletion; versioned core-memory rebuilds with pinned-line preservation,
line diffs, small-diff auto-application, large-diff review gating, approval, and direct user versions;
and the full atomic memory deletion contract across content erasure, tombstones, FTS, sqlite-vec,
events, and a queued core rebuild. Extended the idle worker to schedule and execute due summarize and
consolidate jobs, and injected the served core digest plus latest cumulative session summary into
chat context. Added authenticated memory list/search/create/edit/pin/delete and core get/edit/review/
approve HTTP operations with a matching CLI, secret and budget enforcement, and user-edit embedding
refresh. Seven M6 verification cases cover window rolling, raw-turn retention, pinned content,
small/large diff serving, approval and user versions, deletion crash rollback and consolidation,
HTTP management, and worker scheduling.

## M5 — Hybrid memory retrieval

Implemented sqlite-vec extension loading on every store connection, startup creation and dimension
validation of `memories_vec`, current-memory embedding writes, stale-memory suppression, and raw
FTS/KNN rank access through the store boundary. Added hybrid retrieval with safe FTS query
construction, one-based reciprocal-rank fusion across every lexical and vector list, source-trust
and recency tie breaks, hard validity/sensitivity filters, per-subject deduplication, and token/count
budgets with valid empty results. The idle worker now executes embed jobs, and `/chat` runs retrieval
under a two-second deadline, injects labeled memory blocks, or records pattern-free
`degraded_retrieval` events before continuing without memory. Eight M5 acceptance cases cover the
hand-computed RRF fixture, trust ties, filters and deduplication, pure and chat-level zero results,
error/timeout degradation, and cross-session paraphrased recall through extraction, seeded fake
embeddings, sqlite-vec, and final context injection.

## M4 — Memory store + extraction

Implemented provenance-first memory persistence with atomic supersession, FTS synchronization,
conditional vector-row cleanup, tombstone suppression, source-trust and user-pin conflict policy,
memory audit events, and atomic embedding-job enqueueing. Added schema-constrained turn extraction
using the verbatim §18.2 contract, user-turn-only source-span validation, deterministic candidate
validation, credential/high-entropy rejection with pattern-only events, and explicit/inferred source
classification. Added the SQLite job interface and in-process extract-only worker with priority and
`run_after` claiming, interactive idle gating, graceful/restart recovery, bounded retries, and dead
job events; FastAPI now tracks active chats and owns the worker lifecycle. Fourteen M4 acceptance
cases cover supersession rollback and FTS state, non-verbatim provenance, every required secret
shape, pinned and higher-trust conflicts, inferred-source handling, tombstone non-resurrection,
idle gating, embedding enqueueing, and retry exhaustion.

## M3 — Context assembly + router + tools

Implemented the cache-aware context builder with byte-stable block rendering, explicit trust and
source labels, category and total-budget enforcement, configured request reservation, and
priority admission that never truncates the system policy or current request. Added the pure
rules router, transactional session-and-turn snapshot loading, a typed tool registry with input
schema validation, and workspace-rooted `read_file`/`search_files` builtins behind a three-second,
200 KB-capped, fully audited gateway. `/chat` now offers schemas only for rule-selected tools,
uses structured control output, inserts tool results as untrusted context, and performs exactly
one plain final model call after at most one tool execution. Under budget pressure, surviving
turn history is always a contiguous newest suffix — older turns never bridge a gap left by a
dropped newer turn. Twelve M3 acceptance tests cover exact block order, overflow behavior,
history contiguity, routing, relative/absolute/symlink containment, symlinked-directory
no-follow in `search_files`, output limits, workspace isolation, allowlisting, audit events,
and the one-tool-round ceiling.

## M2 — LLM client + minimal chat

Implemented the async llama.cpp client (`chat`, `chat_structured` via `response_format
json_schema`, `embed`), the deterministic offline fake with canned responses and seeded-hash
embeddings, the FastAPI app with `POST /chat` and `/health` behind an app factory plus a lazy
ASGI entry point for uvicorn, and the interactive chat REPL. `/chat` assembles the verbatim §6.2
system prompt with prior turns, calls the LLM, and commits through the M1 turn contract,
returning `{session_id, turn_id, response, trace_id}`; storage failures map to 500 with the
trace_id and commit nothing. The structured-output fallback (retry once, fall back to plain
chat, append `invalid_control_output`) is implemented and tested ahead of its M3 wiring. Bearer
auth is enforced on every route when the host is not 127.0.0.1, and a non-localhost bind with an
empty token is refused. Thirteen acceptance tests cover the round trip, context assembly,
failure paths, auth, and the fake; verified end-to-end against a stub OpenAI-compatible server
through uvicorn and the CLI.

## M1 — Store + turn commit

Implemented validated TOML configuration with all shipped defaults, spec-format IDs and UTC
timestamps, WAL/foreign-key SQLite connections, transactional numbered migrations, append-only
events, session CRUD, and the atomic user/assistant turn commit with optimistic concurrency,
event emission, and extraction-job enqueueing. Acceptance coverage verifies rollback after an
injected mid-transaction failure, a single optimistic retry followed by failure, stale-version
reload, strictly increasing event sequence numbers, idempotent migrations, database pragmas, and
configuration defaults.
