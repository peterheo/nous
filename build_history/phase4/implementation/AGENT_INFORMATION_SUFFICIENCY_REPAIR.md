# Agent information-sufficiency repair

## Live failure

On 2026-07-19, `task_53231272` asked for today's weather. Its single
`web_search` action succeeded and returned result links, but the snippets did
not contain a trustworthy current temperature or sufficiently detailed
conditions. The plan nevertheless treated `latest.ok` as proof that the
weather lookup itself was adequate, completed an asserted reporting step, and
then emitted `fail` after every plan step had already been marked complete.

No provider, credential, egress, memory-retrieval, or secret-redaction failure
occurred. This was an agent-control contradiction: transport success was
mistaken for information sufficiency, and the decision validator allowed a
completed plan to terminate as failed rather than require a better plan.

## Repair

- Planning guidance now distinguishes successful tool execution from adequate
  returned content. Current-information plans are told to include appropriate
  follow-up search or content-fetch capabilities and not to use `latest.ok` as
  proof that snippets contain the requested facts.
- When observational criteria are mechanically satisfied, the decision prompt
  now asks the model to judge semantic sufficiency. It may complete the step,
  make a non-identical allowed lookup, or revise the plan when evidence is
  missing, stale, or contradictory.
- Once every step is complete, only `finish` or `revise_plan` is accepted.
  `fail`, `ask_user`, and tool/step decisions receive the existing bounded
  structured-output repair instead of creating a terminal contradiction.

The change does not add tools, hosts, authority, dependencies, or automatic
network calls. Existing plan-revision budgets and repeated-action/observation
loop guards remain authoritative.

## Verification

The regression reproduces a weather lookup whose first successful observation
contains links but no current temperature. It proves that the attempted
terminal failure is rejected, a revised plan reads a detailed source, and the
task completes with the concrete weather answer. The adjacent M9 and M12 agent
suites pass (47 tests), covering completion repair, revision budgets, repeated
observations, and side-effect safeguards. The complete offline suite passed 409
tests at the isolated repair point. After the ratified observation-redaction
follow-up, the final complete suite passes 416 tests with two live tests
deselected, and Ruff lint/format are clean. Live replay `task_bc0643c5` answers
the original weather question in five decisions and one search call.
