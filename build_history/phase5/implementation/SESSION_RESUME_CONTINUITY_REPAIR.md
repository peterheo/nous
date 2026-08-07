# Session resume: conversational continuity across shell restarts

**Date:** 2026-08-02
**Trigger:** `task_c17aea00` — "What did we discuss last time?" — failed
2026-08-02T04:10, reported to the operator as an unknown failure.

## Diagnosis

The task ran clean and gave up: 3 of 20 steps, 1 of 30 tool calls,
`consecutive_failures: 0`, no denial, no refusal, nothing in the container log
but 200s. The recorded reason — *"the model reported failure without a stated
reason"* — is `harness/agent/schema.py:300` defaulting an empty `fail` message,
which is deliberate (rejecting it burned a strike per retry and turned a
graceful give-up into `budget exhausted`). That default is not the fault; it is
what hid the fault.

**The goal was unanswerable, and nothing in the loop was broken.** Evidence, in
the order it was gathered:

- **Retrieval worked.** `memory_retrieval_completed` shows 8 candidates and 0
  admitted. Candidate sets vary across tasks, so the query is not stuck, and the
  8 rows here are `calendar.event.interview_blend`,
  `umai_nori.policy.dining_limit`, `project.nous.name` and similar — genuinely
  irrelevant. Rejecting 0/8 was correct. `task_075b3f2d` the previous evening
  climbed 1→8 admitted on the same code.
- **The plan was the only one available.** v1 was `search_files` for
  "conversation logs or memory files", then `read_file` on the newest. Step 1
  completed; step 2 had no file to read.
- **The conversational record exists but is unreachable.** `turns` holds 18 rows
  across 8 sessions, most recently `sess_71363351` (2026-08-01T03:51).
  `summaries` is **empty** — correctly, because `store/jobs.py:196` enqueues
  `summarize` only when a session's unsummarized turns exceed
  `recent_turn_budget`, and these sessions hold 2–4 turns. `core_memory` v9
  holds identity facts, not conversation. No registered tool reads
  `turns`/`sessions`/`summaries`.
- **The mechanism that should have covered this was starved.**
  `agent/context.py:88` already assembles `[PRIOR TASK CONTEXT]` — the last
  three terminal tasks' goal, status and result — plus
  `[UNTRUSTED PRIOR ACTION CONTEXT]`. It is fed by
  `tasks.prior_session_context`, which scopes to `session_id`.
  `agent_ui.run_shell` created a **new session on every launch**, so that scope
  could never span a shell restart.

The `/new` command is the tell. It exists to "start a fresh conversation"; if
every launch already starts one, `/new` is a distinction without a difference.

## Decision

**Repair**, not augment or remove. The continuity mechanism exists, is already
wired into planning, decision and finish, and is bounded. It was receiving an
empty input. A recall tool over `turns`/`summaries` was considered and rejected:
it would be a second read path beside `prior_session_context` while leaving the
starved one in place, against the standing rule that no new path may keep a
broken one alive — and its data source is nearly empty anyway.

## Change

| File | Change |
| --- | --- |
| `harness/store/sessions.py` | `most_recent(database, *, partition="personal")` — last-active session in one partition, or `None`. |
| `harness/store/tasks.py` | `create` touches `sessions.last_active_at` in its existing transaction; no `version` bump. |
| `harness/api/models.py` | `TaskSessionCreate { resume: bool = False }`. |
| `harness/api/routers/tasks.py` | `POST /task-session` honours `resume`, returns `{session_id, resumed}`. |
| `harness/cli/agent_ui.py` | `create_session(resume=...)` returns `(id, resumed)`; the shell resumes on first request and prints that it did. |

Ordering is `last_active_at`, not `created_at`, so an abandoned shell opened
after a real conversation does not become what "last time" refers to. Task
sessions commit no turns, so task creation is their only activity signal — hence
the touch in `tasks.create`. It deliberately leaves `version` alone: `version`
is the §5.1 turn-commit optimistic lock, and moving it from the task path would
fail an unrelated in-flight chat generation that observed the transcript
correctly. None of the three §5.1 contracts is touched or split.

The API default is unchanged, so nothing else starts inheriting context.
Partition scoping defaults to `personal`, the conservative side, so resume can
never carry a work conversation into a personal one (Phase 8 §6.4).

## Tests — red before green

`tests/store/test_sessions.py`
1. `most_recent` returns `None` before any session exists.
2. It follows activity, not creation order — committing a turn on the older
   session moves it to the front.
3. Creating a task makes its session the one to resume, **and leaves `version`
   untouched**.
4. It is partition-scoped, defaults to `personal`, and refuses an unknown
   partition.

`tests/integration/test_request_flow.py`
5. `/task-session` defaults to a fresh session; `resume: true` returns the prior
   one; resuming twice is stable.
6. Resuming with no prior conversation creates one and reports `resumed: false`.

All six failed first. Offline suite: **539 passed**, ruff clean.

## Verification against live rows

Replayed on a copy of `/data/harness.db` (`docker cp`), excluding the session
the failing request itself minted, to reproduce what the shell would have
resumed at 04:10:

```
shell would have resumed: sess_31ff0525 2026-08-01T19:56:48Z
prior tasks the agent would see: 2
  - completed | Hi Nous, where should I go to eat in Barcelona?
  - failed    | I'm going to be in Spain and France from August 31 to September 17...
```

Both prior conversations arrive in `[PRIOR TASK CONTEXT]` with their results —
the answer the failed task was asking for.

## Not addressed

- A bare `fail` still records no reason. The default is deliberate and changing
  it re-opens the strike-burning fault; making the model *supply* a reason is
  prompt guidance, not a code path, and is out of scope here.
- Cross-partition and cross-session recall remain impossible by construction.
  Resume gives continuity along one conversation, not search over all of them.
- `summaries` stays empty for task-only sessions, since tasks commit no turns.
  Continuity here rides on `prior_session_context`, which is bounded to three
  tasks and does not depend on summarization.
