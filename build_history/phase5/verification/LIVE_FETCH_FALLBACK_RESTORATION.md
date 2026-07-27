# Live Verification — Content-Fetch Fallback Restoration

- **Verified:** 2026-07-27, against the production container (`nous`), the
  live database, the live Firecrawl backend, and the live generation model
- **Verdict:** complete — root cause identified from the live event log, fixed,
  deployed, and re-verified by rerunning the exact failing goal
- **Trigger:** two consecutive task failures on the goal "Hi Nous, what's the
  weather for tomorrow?" (`task_bf69565a` 12:22, `task_0bc8c304` 12:43)

## Root cause

`_FETCH_FALLBACK_TOOLS` held a single entry, `mcp.firecrawl.scrape`. When the
unreachable-backend withdrawal disabled `firecrawl` at 01:22:50 that same day,
`plan.augment_fetch_steps` began matching nothing and silently stopped
augmenting, with no event marking the loss. The guarantee recorded on
2026-07-24 — that a `web_fetch` step always has a legal move for arbitrary
pages — was gone.

The live plan revisions for `task_0bc8c304` show the consequence exactly:

| version | step tools | outcome |
| --- | --- | --- |
| 1 | `["web_search"]` | ok, snippets insufficient |
| 2 | `["web_search"]` | ok, snippets insufficient |
| 3 | `["web_fetch"]` | `action_denied: host_not_allowed` |
| 4 | `["web_fetch"]` | `action_denied: host_not_allowed` |

Denial was correct: `[egress].allowed_hosts` holds only the search worker and
the tailnet reminder host, so an AccuWeather URL can never pass. With the
revision budget spent on the same wall, the task failed. Search was never
implicated — both search steps succeeded.

## Correction to the record

The preceding DECISIONS.md entry attributes the backend's death to OOM
("containers had been OOM-dead (exit 137)"). The container state does not
support that: all six report `OOMKilled=false` and exited within seven seconds
of each other (22:28:22–22:28:29Z on 2026-07-22), which is a coordinated stop,
not the OOM killer picking victims. All six carry `restart: unless-stopped`
and did not return across two subsequent reboots, consistent with an explicit
`docker compose stop`. The withdrawal mechanism that entry describes is
unaffected — the backend was genuinely unreachable either way — but the cause
attribution should not be relied on when sizing memory for this host.

## Fix

`_FETCH_FALLBACK_TOOLS` now carries `mcp.exa.get_contents` alongside
`mcp.firecrawl.scrape`. `augment_fetch_steps` skips unregistered or un-offered
entries and now applies the list to lookup steps naming either `web_fetch` or
`web_search`. The latter closes the follow-up `task_9f3fba1f` failure: after a
successful search returned insufficient snippets, its attempt to fetch content
was denied because the active step allowed only `web_search`. Recorded in
DECISIONS.md (2026-07-27, "The content-fetch fallback is a list, not a single
tool").

Acceptance tests added to `tests/m9/test_policy_denial_revision.py`: the
withdrawn-firecrawl case reproduces the production state directly, and an
ordering case asserts every registered fallback is appended to both fetch and
search lookup steps. Both failed before the change and pass after. The final
offline suite is 812 passed, 2 deselected; `ruff check` and
`ruff format --check` are clean.

## Backend restoration

The Firecrawl stack was restarted (`deploy/firecrawl`, `docker compose up -d`)
and all six services came up. Host memory was unaffected: 2435 MB available
before, 2774 MB after, with both llama servers untouched — the per-container
`mem_limit` caps (~5.3 GB total) bound the stack inside its own cgroups.
`firecrawl-isolation.service` reports `enabled`, so the iptables egress rules
this stack depends on are now reboot-durable, closing the limitation left open
in the 2026-07-19 attach record.

The MCP server was re-enabled with `python -m harness.cli.mcp enable firecrawl`
(an operator-recorded act; `mcp_servers.enabled` back to 1). Per the same-day
decision that `test` reports success against a corpse, connection testing was
not treated as proof: a real `/v1/scrape` of `https://example.com` through the
backend the bridge dials returned `success: true` with 180 bytes of markdown.
The `nous` container runs `network_mode: host`, so the probed namespace is the
bridge's own.

The image was rebuilt and `nous` recreated, since the running image predates
the fix. Confirmed in-container: `plan._FETCH_FALLBACK_TOOLS` reads
`('mcp.firecrawl.scrape', 'mcp.exa.get_contents')`, and all four MCP servers
report enabled.

## Live rerun

`task_32671a00` — the same goal, verbatim — **completed**, spending
`revisions: 0, failures: 0, consecutive_failures: 0, tool_calls: 1` against
the failed run's three exhausted revisions. It answered off `web_search`
alone, so it demonstrates the task no longer dies but does not itself
exercise the fallback.

`task_3163bde7` — "Fetch the page at https://example.com and report its main
heading text" — forces a fetch step and supplies the direct proof. The model
planned `["web_fetch"]`; the committed plan reads:

```
["web_fetch", "mcp.firecrawl.scrape", "mcp.exa.get_contents"]
```

Execution then showed the intended mid-step self-correction. `web_fetch` was
denied `host_not_allowed` at 12:58:01 — example.com is not allowlisted, as
expected — and 5 seconds later the model dispatched `mcp.firecrawl.scrape`
inside the same step, reaching `confirmation_requested`. No revision was
consumed and no strike cascade began, which is precisely what the single-entry
list had made impossible. The task was cancelled at the confirmation prompt:
the fallback dispatch was the property under test, and the backend's ability
to scrape was already proven directly above.

## Not done

Peter asked for Brave alongside exa and firecrawl. It does not exist in this
repo: no `servers/brave_bridge.py`, no credential, no `[egress]` allowlist
entry, no Phase 5 registration or ratification. Adding it is new server
surface requiring the full attach ceremony, not part of this fix, and is left
for an explicit decision.
