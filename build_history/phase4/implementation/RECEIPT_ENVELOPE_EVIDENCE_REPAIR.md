# Implementation: receipt-envelope evidence paths and graceful `fail`

Triggered by `task_380154df` (2026-07-27, "Hi Nous, what's the weather for
tomorrow?"). The task reached `completed` but only after 5 failures, 3 plan
revisions, 18 steps and 8 tool calls, and its answer was a give-up: "I wasn't
able to fetch a live forecast."

## What actually happened

The first `web_search` at +20s succeeded and carried the answer — an AccuWeather
snippet reading "Tomorrow: Sunshine and a few clouds with a thunderstorm in
spots in the afternoon … Hi: 84°". The step's completion criterion was
`evidence: "latest.output.results"`, which does not resolve: every HTTP tool
routes through `gateway._execute_http`, which wraps its payload as
`{"status_code", "body"}` (`harness/tools/gateway.py:526`). The resolvable path
was `latest.output.body.results`. Verified against the stored receipt:

```
output.results       -> False   # what the planner wrote
output.body.results  -> True    # actual shape
```

Two `decision_refused: completion_criteria_failed` events, a `loop_detected`,
and a plan revision later, the answer was gone.

The same class recurred on the Exa branch as `latest.output.mcp_result.text`,
where MCP content nests at `output.mcp_result.results.0.text`. `_field`
(`harness/agent/validators.py:88`) has always accepted digit segments as list
indices; nothing documented it.

This is the fourth appearance of the evidence-path class. The 2026-07-25 repair
(`ab31bdd`) documented the `output.mcp_result` nesting only, so the HTTP `body`
wrapper and list indexing stayed unstated.

## Changes

`harness/agent/plan.py` — `_OBSERVATION_GUIDANCE` now enumerates all three
envelope shapes rather than one general rule plus one exception:

- built-in local tools: `latest.output.<field>`
- HTTP tools (`web_search`, `web_fetch`, `create_reminder`, `verify_reminder`):
  `latest.output.body.<field>`, with "Never write latest.output.results" stated
  explicitly, because the previous "`latest.output.<field>`" line actively
  invited that mistake
- `mcp.*` tools: `latest.output.mcp_result.<field>`

and documents list indexing by example, contrasting the resolvable
`latest.output.mcp_result.results.0.text` against the unresolvable
`latest.output.mcp_result.text`.

Prompt text only. `_EVIDENCE_PATH` already admits every documented form (its
per-segment class `[A-Za-z0-9_-]+` matches bare digits), and `_field` already
resolved them, so no validator behavior changed.

`harness/agent/schema.py` — a `fail` decision with a missing or blank `message`
now defaults to "the model reported failure without a stated reason" instead of
raising `SchemaValueError("fail_message")`. This trap was recorded on
2026-07-25 and fired twice more in this task: `message` is explanatory only on
this branch (`graph.dispatch_decision` copies it to `fail_reason` and the task
fails either way), so rejecting it burnt a consecutive-failure strike per retry
and converted a graceful give-up into "budget exhausted". `ask_user` keeps
raising — an empty question has no sensible default and the operator sees it.

## Operational change, not code

`mcp.firecrawl.scrape` failed both its calls with `upstream_transport_error`.
The firecrawl backend containers have been OOM-dead (exit 137) since
~2026-07-22, but `mcp_servers.enabled` was still 1, so the tool stayed in the
catalog and `plan.py:64 _FETCH_FALLBACK_TOOLS` kept auto-injecting it beside
every `web_fetch` step. Disabled through the existing supported path:

```
python3 -m harness.cli.mcp --config /data/config.toml disable firecrawl
```

Recorded live as `mcp_server_disabled`, `mcp_tools_unregistered`,
`mcp_server_process_exited`. Reversible with `enable` once the backend is back.

The structural gap behind it: the firecrawl **bridge** is a local stdio process
that connects fine; only its upstream HTTP backend is dead. So `connect`, and
therefore the `enable` and `test` endpoints, all succeed against a dead backend.
This was first raised as a governance question and left unbuilt; Peter directed
it be closed, recorded in DECISIONS.md 2026-07-27.

## Withdrawing unreachable servers

`harness/mcp/manager.py` — `call_tool` now counts consecutive results carrying
`upstream_transport_error` per server and, at `[mcp].unreachable_call_limit`
(new, default 2), emits `mcp_server_unreachable` and runs the existing
`disconnect` path, which already unregisters the tools and stops the process.
The default sits below the agent's `max_consecutive_failures` of 3 so a dead
backend stops costing strikes before it kills the task.

The counter resets on any non-matching result, so the failures must be
consecutive, and `invalid_argument:*` and every other tool error leave it
untouched — a tool the model calls wrongly never withdraws a healthy server.
`upstream_transport_error` is the only reason treated as a health signal because
it is the only one that means the upstream did not answer:
`servers/http_bridge.py:126` raises it for `URLError`/`OSError` alone and
`stdio_mcp` returns its text verbatim.

`mcp_servers.enabled` is deliberately left at 1, so the withdrawal is
process-local rather than an operator-recorded act: a restart reconnects, and
`mcp ... enable <name>` restores it sooner.

Still not built, and accepted: upstream probing at connect or `test` time. That
needs a health protocol in every bridge, which is real new surface with no
milestone behind it. `test` therefore still reports success against a dead
backend, and the first task to use a tool is the one that discovers otherwise.
