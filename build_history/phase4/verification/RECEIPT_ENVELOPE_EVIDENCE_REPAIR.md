# Verification: receipt-envelope evidence paths and graceful `fail`

## Offline

`tests/maintenance/test_evidence_envelope_guidance.py` — pins the three
envelope shapes against receipt fixtures copied verbatim from the failed task's
stored receipts, so the assertions are about real shapes rather than assumed
ones:

- `test_http_payload_resolves_only_under_body` — `output.body.results` resolves,
  `output.results` (the path the planner actually wrote) does not.
- `test_mcp_content_resolves_only_through_the_results_index` —
  `output.mcp_result.results.0.text` resolves, `output.mcp_result.text` does not.
- `test_local_tool_payload_stays_a_direct_child_of_output` — the local shape is
  unchanged by the repair.
- `test_evidence_path_pattern_admits_every_documented_form` — `_EVIDENCE_PATH`
  accepts all five documented forms, so nothing the guidance now recommends is
  rejected at plan validation.
- `test_guidance_documents_all_three_envelope_shapes_and_indexing` — the prompt
  states each form and names the `latest.output.results` mistake explicitly.

`tests/maintenance/test_fail_decision_message.py` —
`test_fail_without_message_defaults_instead_of_raising`,
`test_fail_with_unusable_message_defaults` (parametrized over `""`, whitespace,
`None`, and two non-string types), `test_fail_preserves_a_real_message`, and
`test_ask_user_without_message_still_raises`.

`tests/maintenance/test_mcp_unreachable_backend.py` — the circuit breaker, using
a scripted client that replays fixed `MCPCallResult`s:

- `test_repeated_unreachable_upstream_withdraws_the_tools` — one
  `upstream_transport_error` leaves the tool registered; the second withdraws it
  and records `mcp_server_unreachable`.
- `test_withdrawal_leaves_the_operator_row_enabled` — `mcp_servers.enabled`
  stays 1, so the withdrawal is process-local and not an operator-recorded act.
- `test_a_success_between_failures_resets_the_count` — failures must be
  consecutive.
- `test_model_caused_errors_never_withdraw_a_healthy_server` — five
  `invalid_argument:url` results in a row change nothing.
- `test_calls_after_withdrawal_are_refused_rather_than_retried` — the next call
  raises `mcp_server_removed` instead of reaching the dead backend again.

Full offline suite: **762 passed, 2 deselected** in 23.77s. `ruff check .`
clean; `ruff format --check .` reports 235 files formatted.

## Live

The decisive check, run against the live generation server (`peter-sys:11235`)
driving the real `plan.produce` path with the exact goal that failed, "Hi Nous,
what's the weather for tomorrow?".

**Post-fix, 4 runs, 4/4 correct** — every run wrote the resolvable HTTP path:

```
PLAN COMMITTED, version 1
  seq1 tools=['get_current_time', 'add_duration']
    [observational] evidence='latest.output.iso8601'
  seq2 tools=['web_search']
    [observational] evidence='latest.output.body.results'
  seq3 tools=[]
    [asserted]
plan_rejected events: none
```

**Pre-fix control**, same script with `_OBSERVATION_GUIDANCE` monkeypatched back
to its previous text, 2 runs: run 2 reproduced the exact failing path
`latest.output.results`; run 1 fell back to `latest.ok`, which resolves but is
the weak evidence `_INFORMATION_SUFFICIENCY_GUIDANCE` already warns against.
Neither run produced `latest.output.body.results`.

So the corrected path is attributable to the guidance change and not to sampling
luck.

**MCP list indexing, 3 runs, 3/3 correct.** Confirmed live by registering one
`mcp.exa.search` spec through `registry.swap_dynamic` — the planner only needs
to see a tool whose ID begins with `mcp.` — and giving it a goal that tool alone
can serve:

```
seq1 tools=['mcp.exa.search']
  [observational] evidence='latest.output.mcp_result.results.0.title'
  [observational] evidence='latest.output.mcp_result.results.0.title'
  [observational] evidence='latest.output.mcp_result.results.0.text'
```

Every path is indexed. The unindexed form the failed task wrote,
`latest.output.mcp_result.text`, appeared zero times.

The circuit breaker is covered offline only. Exercising it live means killing a
backend under a running task, which is not worth staging: its trigger is one
string on one code path, and the five tests pin both directions of it.

## Not verified here

The code changes are green in the working tree. Deploying them needs an image
rebuild, since the running `nous` container predates them. Firecrawl's disable
is already live, being a store change rather than a code change.
