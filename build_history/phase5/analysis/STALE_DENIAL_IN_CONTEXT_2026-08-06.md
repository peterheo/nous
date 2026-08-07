# Stale tool denial in model context — `task_1a86314f` (2026-08-06)

## Symptom

The operator asked "can you tell me what the last email I got is about?". The
harness read the mailbox correctly, then failed without ever opening the
message:

```json
{"completed_steps":["List the most recent email messages to identify the latest one."],
 "performed_effects":[{"action_id":"action_7baa9e13","tool_id":"mcp.gmail.list_messages"}],
 "reason":"plan rejected: P5_REVISION_PROGRESS",
 "spent":{"consecutive_failures":0,"failures":1,"revisions":2,"steps":6,"tool_calls":1}}
```

## Trace

```
21:04:15  plan v1 (plan_542db50c)  step1 list_messages, step2 get_message
                                   step1 criterion: latest.output.mcp_result.messages.0.message_id
21:04:20  dispatch list_messages → confirmation parked
21:04:32  operator confirmed
21:04:33  action_completed. receipt: {"mcp_result":{"results":[{...}],"truncated":true}}
          the criterion cites `messages`; the bridge emits `results` → step1 stays active
21:04:35  action_denied  tool_not_allowed  mcp.gmail.get_message
                         allowed_tools: ["mcp.gmail.list_messages"]      ← step-1-scoped
21:04:51  plan v2 (plan_f5f228fc)  criterion path fixed to results.0; get_message dropped
21:05:09  plan v3 (plan_9a11ea3d)  get_message restored as step 2
21:05:14  step1 verifies → completed. active step = 2 (get_message)
21:05:30  plan_rejected  P5_REVISION_PROGRESS
21:05:36  plan_rejected  P5_REVISION_PROGRESS  → failed
```

## Fault

`harness/store/tasks.py::recent_observations` applied its plan boundary to
`plan_rejected` only. Replaying the observation feed as of the final iteration
reproduces what the model was holding:

```json
{"kind":"event","type":"action_denied",
 "payload":{"allowed_tools":["mcp.gmail.list_messages"],
            "reason":"tool_not_allowed","tool_id":"mcp.gmail.get_message"}}
```

Its active step's only tool was `mcp.gmail.get_message`. `allowed_tools` is
`sorted(step.tools)` for the step active at denial time (`graph.py:606`), so
two revisions had replaced the steps that payload was measured against. The
context asserted, falsely, that the one tool the plan required was forbidden.

The model revised `get_message` out. That left only the completed listing step,
which is precisely what `P5_REVISION_PROGRESS` exists to refuse, and it was on
its last revision.

This is the `task_9f3fba1f` defect one event type over, at the same call site —
see the comment that fix left at `tasks.py:2257`.

Other revise routes were ruled out: `deny_decision_or_revise` requires
`consecutive_failures >= 2` (it was 0, reset by the step completion), and the
loop and refusal routes require `loop_detected` / `decision_refused` /
`completion_without_tool_call` events, none of which exist in this task. The
final revision was the model's own decision.

## Contributing fault

`list_messages` documented its per-message fields but never its envelope, so
the only naming a planner could see was Google's `messages`. `get_message` was
equally silent about `message` — and plan v3's step-2 criterion had already
guessed `latest.output.mcp_result.subject` over `…mcp_result.message.subject`,
so the task would have failed again on the same class had it reached step 2.

## Repair

Both under an explicit remove / repair / augment decision (repair, and augment
respectively), recorded in `DECISIONS.md` 2026-08-06.

1. `recent_observations` applies the existing plan boundary to `action_denied`
   with reason `tool_not_allowed` as well as to `plan_rejected`. Every other
   denial reason keeps replaying: `host_not_allowed` is an egress fact and
   `path_denied` a workspace fact, and no revision repairs either. Audit rows
   are untouched — this governs model-context lifetime only.
2. Both Gmail tool descriptions name the envelope they return and the paths a
   criterion needs (`results[0].message_id`, `message.subject`).

Nothing was removed.

## Coverage

Red first, both.

- `tests/store/test_tasks.py::test_planning_feedback_a_revision_resolved_leaves_model_context`
  — parametrized over four event shapes. Failed on the `tool_not_allowed` case
  alone; the `plan_rejected`, `host_not_allowed` and `invalid_decision_output`
  cases passed before the change and still pass. This also restores the
  `task_9f3fba1f` regression coverage, which was lost when
  `tests/maintenance/` was consolidated away.
- `tests/contract/test_provider_bridges.py::test_the_gmail_listing_names_the_envelope_a_caller_must_read`
  — asserts each Gmail tool's description names every top-level key it
  actually returns. Contract invariant 1, from the caller's side.

Offline suite 580 passed, 6 deselected. `ruff check` and `ruff format --check`
clean.

## Deploy note

A tool description is inside the MCP snapshot hash
(`harness/mcp/manager.py::_snapshot`), so deploying this raises
`mcp_drift_detected` for both Gmail tools and leaves their
`acked_snapshot_sha256` stale. Neither has a policy override, so nothing is
reverted, and there are no grants to forfeit — but both need re-acking:

```sh
python -m harness.cli.mcp ack gmail list_messages
python -m harness.cli.mcp ack gmail get_message
```

## Not repaired here

- The 3 dead jobs at 17:32 today are unrelated: `503 Service Unavailable` from
  `peter-sys:11235`, which killed `task_a86c2e43`. They are what leaves health
  `degraded`.
- The step-scoped denial at 21:04:35 was correct. The model jumped ahead of its
  plan and the guard did its job; it is unchanged.
