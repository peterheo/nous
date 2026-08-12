# The Phase 9 standing-grant candidate pair (2026-08-12)

Phase 9 has been live and empty since 2026-08-05: `[grants].enabled = true`,
zero grants, because the ledger reported zero eligible pairs across 76. This
record is the act that starts the first eligibility clock, and the design
reasoning behind the pair it starts it for.

## Why this pair and no other

`harness/grants/ledger.py:48-58` counts only actions that are `completed`,
`requires_confirmation = 1`, and carry a `confirmed_at`. A tool whose policy is
`not_required` therefore accumulates nothing, forever, and a grant over it would
relax nothing. Reading `mcp_tool_policies` against the live database leaves
exactly one candidate:

| tool | effective confirmation | snapshot acked |
|---|---|---|
| exa.*, cloudflare.search, firecrawl.*, gcal.list_events, gcal.get_event, nous-status.* | `not_required` | — |
| gcal.create_event, gcal.update_event | always (`mcp/manager.py:244`) | **no** |
| **gmail.list_messages** | **always** | **yes** |
| gmail.get_message | always | yes, but `message_id` differs every call |

`create_reminder` (`tools/external.py:151`) is always-confirmed but takes a
timestamp. So the only tool on this deployment that can *both* accumulate
evidence and benefit from a grant is `mcp.gmail.list_messages` — which is also
the mailbox watcher the initiative work of 2026-08-07 was enabled for.

## The pair

```
tool_id      mcp.gmail.list_messages
arguments    {"query": "is:unread newer_than:1d", "max_results": 10}
shape_sha256 69b796780b3b61a4ed14aa72e2fc2ece053dfc83121200bf1d62e3127aa326ec
```

The design constraint that decides everything: the ledger groups by *byte-exact*
argument identity (`ledger.py:79-82`), and `registry.validate` returns the
model's arguments verbatim with no default injection (`tools/registry.py:299`),
so an omitted optional parameter is a different pair rather than the same pair
with a default. **Every time-dependence must therefore live in the tool's
semantics, never in the arguments.** `newer_than:1d` is a Gmail relative
operator: the string is frozen while the window it selects slides forward daily.

This is exactly what killed `mcp.gcal.list_events` as a candidate — its
`time_min`/`time_max` are absolute ISO timestamps, so 15 confirmed executions
produced 15 distinct shapes and no evidence at all. Same tool class, same
intent, opposite outcome, purely from where the clock lives.

## What was created

- `template_c16e79b3` — `gmail-unread-watch`, bound to the ratified
  `parked_action_reminder` class, budgets `max_steps=8`, `max_tool_calls=1`,
  `max_plan_revisions=2`. `max_tool_calls=1` is load-bearing: it makes "call it
  exactly once" structurally true, so a task cannot emit a second, differently
  shaped dispatch.
- `schedule_bf1edd0b` — `0 12,17,22 * * *` (UTC), enabled: 08:00/13:00/18:00
  local, three fires a day, all outside the 22:30-07:30 quiet window, and
  exactly the ratified daily budget of the `parked_action_reminder` class.

## Live probe before committing to the cadence

A one-shot schedule (`schedule_8edc6b40`, since removed) fired at 09:05:00Z.
`task_e4bfcb39` dispatched `action_9ddf37f9` and parked:

```
tool_id    mcp.gmail.list_messages
arguments  {"max_results":10,"query":"is:unread newer_than:1d"}
status     pending, requires_confirmation=1, confirmed_at=NULL
digest     69b796780b3b61a4ed14aa72e2fc2ece053dfc83121200bf1d62e3127aa326ec
```

The digest is byte-identical to the designed one, so the goal template does pin
the arguments through the model. Two further things the probe settled:

- **The parked branch of Phase 11 composition now has live evidence.** The
  2026-08-07 verification recorded that `pending_message_action` had only ever
  run against a *completed* task and that the `waiting_for_user` branch was
  covered by a store test alone. `message_41d75eeb` was composed from this
  parked action, which is that branch running in production.
- **`hold_reason: quiet_hours`** — 09:05Z is 05:05 local, so the reminder was
  held rather than pushed. Correct behavior, and the reason the ratified cadence
  fires in the operator's daytime: a held reminder means no push, and no push
  means no confirmation inside the deadline.

## What accrual requires, and what breaks it

Thresholds are `eligibility_min_clean = 30`, `eligibility_min_days = 14`,
`eligibility_max_corrections = 0` — all still provisional placeholders. Three
fires a day for 15 days yields 45 clean over ~14.4 days. Simulated against the
real modules on a scratch database: 45/14.42 → `eligible=True`, and
`granting.create` issues the grant with snapshot
`{clean:45, corrections:0, span_days:14.417}`.

The asymmetry worth remembering:

- A **stray argument** costs one confirmation. It forms its own dead pair and
  leaves the good one untouched (simulated: 45/14.42 survives beside a 1/0.00).
- A **single correction** costs a week. `ledger.py:86-92` resets the window to
  the moment the correction was recorded; a `flag` on a day-7 action collapsed
  45/14.42 to 22/7.00 and `eligible=False`. Do not use `nous grants correct` on
  an action of this pair unless the tool genuinely did something wrong.
- A **missed confirmation** costs one row and nothing else. Scheduled tasks get
  `[schedules].default_task_deadline_s = 3600`, so an unconfirmed fire expires
  after an hour, contributes no evidence, and resets nothing.
- **Changing `query` or `max_results`** starts a fresh 14-day clock, because it
  is a different pair by construction.
- **Editing the gmail bridge** changes the tool snapshot, which is MCP drift:
  re-ack is required before a grant can be created, and would suspend a live one.

The `not_required` shortcut is the anti-pattern this whole exercise exists to
refuse: it would stop the parking immediately, and also destroy the evidence
stream and make the grant meaningless. Blanket un-audited authority is what
Phase 9 replaces, not what it settles for.

## Monitoring

```sh
python -m harness.cli.grants --config config.toml report --eligible-only
python -m harness.cli.grants --config config.toml report   # full ledger
```

Check after the first day. The pair must show `clean=3` on **one** shape. Two
shapes on day 1 means the model is varying its JSON and the goal text needs
repair — which costs a day now and a fortnight on day 12.

## What this does not do

No grant exists and none can be created before ~2026-08-27. When the pair does
turn eligible, `RISKS.md` binds the M34 entry-time re-ratification to happen
*first*: "Reopen at the first grant actually created — that is the moment this
risk becomes live rather than latent, and the M34 re-ratification of every
threshold is owed before it." The accumulation window is the natural time to
write that memo, since it will finally have measured numbers to confirm or
replace the placeholders with.

## The four questions

1. *What new thing can the system now do?* Nothing new. Three scheduled tasks a
   day dispatch one read-only Gmail metadata listing that parks for
   confirmation, exactly as any Phase 6 scheduled external action does.
2. *What must never happen?* The pair must not accumulate evidence the operator
   did not personally confirm, and no widened shape may ever be granted. Both
   are structural: `confirmed_at` is required by the ledger query, and
   `granting.create` takes a digest rather than a typed shape, so the shape
   granted is the one the evidence was earned against.
3. *Which tests prove those boundaries?* `tests/unit/test_grants.py`,
   `tests/store/test_grants.py`, `tests/store/test_standing_grants.py`,
   `tests/security/test_grant_abuse.py` (34 passing), plus the live probe above.
4. *How does it recover halfway through?* An unconfirmed fire expires at the
   deadline with a partial result; a failed fire records no evidence; neither
   resets the window. The next fire is independent of both.
