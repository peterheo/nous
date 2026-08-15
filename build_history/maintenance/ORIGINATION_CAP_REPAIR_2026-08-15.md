# Origination cap — a lifetime quota repaired into a concurrency bound

Date: 2026-08-15

## Outcome

`[chat].auto_task_max_per_session` now bounds tasks a conversation has **in
flight**, not tasks it has ever created. A settled task releases its slot. The
configured value is unchanged at 3.

## The fault

Reported from the phone as "a task limit of 3" that made a long chat useless.

`harness/store/tasks.py:count_for_session` was
`SELECT COUNT(*) FROM tasks WHERE session_id = ?` with no status filter, and
`harness/api/routers/chat.py:653` compared that total against the cap. Terminal
rows — `completed`, `failed`, `cancelled`, `expired` — therefore held their
slots forever, making the cap a lifetime quota. Once a session had originated
three tasks, every later turn in that session refused to act for the rest of
its life.

**Why the phone and not the terminal.** `nous-mobile` re-pins the session id
from each reply (`src/voice/conversation.ts:127`), and a `BUILD_SPEC_MOBILE.md`
§6.5a conversation session runs hands-free until the human taps out, so one
mobile conversation is long-lived by construction. A REPL session churns often
enough that the quota rarely binds.

**The refusal compounded it.** It read "Start a new conversation, or wait for
that work to finish" — and waiting could never help, because waiting is exactly
what moved a row into the statuses that still counted. This is the recovery
message failure `CLAUDE.md` already records under *Traps*: a denial that names
an alternative which does not exist.

App-created tasks were checked and are not implicated: `app/new-task.tsx:37`
calls `createTask(goal.trim())` with no session, so those rows carry a null
`session_id` and never counted.

## Decision

**Repair**, not augment. No flag, no second counter, no config switch selecting
between semantics — the old counting is gone rather than kept alive behind a
branch. Raising the number instead was considered and rejected at the operator's
direction: it buys a longer runway on the same one-way counter and leaves the
false refusal in place.

## Implementation

- `harness/store/tasks.py` — `count_for_session` renamed
  `count_in_flight_for_session` and filtered with `NOT IN (TERMINAL_STATUSES)`,
  mirroring the placeholder idiom already used by `prior_session_context`. The
  rename is deliberate: the meaning changed, and a stale name is how the next
  reader re-derives the wrong bound. One caller.
- `harness/api/routers/chat.py` — `started` → `in_flight`; the refusal now
  reports what is running and names two alternatives that are both true
  ("Ask me again once one of them finishes, or start a new conversation").
- `config.toml` and `harness/config.py` — comments corrected; they had both
  documented the lifetime reading.

No migration, no schema change, no new config, no spec amendment.
`BUILD_SPEC.md` §6.1's 2026-08-09 amendment requires only that origination be
capped per session by this key, enforced in code rather than by prompt, and
that stays true.

## Verification

Red before green in both halves, in the test that already owned the invariant
(`tests/integration/test_chat_origination.py::test_origination_is_bounded_per_conversation`,
extended rather than duplicated):

1. The wording assertion failed against the old refusal text.
2. After correcting only the message, the settlement assertion failed on its
   own — `assert 2 == 3` — proving the counter was the fault and not the prose.
3. Both pass with `count_in_flight_for_session` in place.

The injection-loop bound the cap exists for is unchanged and is still proven by
the same test: the tasks it creates are all non-terminal, so that property never
depended on counting settled work.

Full offline suite: 690 passed, 10 deselected. `ruff check` and
`ruff format --check` clean.

No live probe: the assembled prompt did not change. The refusal is rendered by
code and returned verbatim, never passed back through the model.

## Owed

Deployment. The container bakes the source (`docker-compose.yml` has no source
mount), so this reaches the phone only after
`docker compose up -d --build nous`.
