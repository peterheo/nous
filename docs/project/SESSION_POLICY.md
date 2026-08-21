# Claude Code session policy

These are Claude Code session settings, not harness settings — the model Nous
itself runs is the llama.cpp endpoint, unaffected by anything here. CLAUDE.md
carries the short form; this file is the full table.

Pick model and effort once per session with `/model`; switching mid-session
invalidates the prompt cache, so finish the current coherent stage and start a
fresh session rather than switching partway. Use the lowest effort that
reliably satisfies the task, and raise it for interacting invariants, durable
contracts, or hard verification — not for file count or diff size.

Default is Opus 5 at `high` — one step below Claude Code's `xhigh` default,
deliberately. Opus 5's `low`/`medium` are unusually strong and are the primary
cost lever here: prefer stepping effort down over stepping the model down,
since a model swap costs the cache and often a second pass. Fast mode (`/fast`)
is Opus 5 at roughly double the token cost for latency only — leave it off
unless a human is waiting. Haiku 4.5 takes no effort setting.

This session policy governs the top-level Claude Code session — the relay,
typically Opus 4.6, that talks to the operator and never edits code itself.
Below it, the relay routes work through two further tiers via subagent `model`
overrides: Opus 5 as the spec/reasoning engine (`Plan`, `investigator`,
`reviewer` — designs, diagnoses, and reviews, all read-only or plan-only), and
Sonnet 5 as the implementer (`builder` — the only agent that writes code or
commits). The table below states each task's tier; "Model" names which of the
three does the work.

| Project task | Model | Effort |
| --- | --- | --- |
| Milestone implementation — acceptance tests first, then the code | Opus 5 specs the design (`Plan`), Sonnet 5 builds it (`builder`) | `high` |
| Anything on a durable-contract path: the three §5.1 transaction contracts, `harness/store/`, the LangGraph agent runtime, secrets/egress, grants, schedules | Opus 5 specs it, Sonnet 5 builds under RULES stating the contract | `xhigh` |
| Spec reconciliation: §0 entry gates, §9 stop lines, §0.2 amendments, DECISIONS.md entries, phase-gate reports | Opus 5 | `xhigh` |
| Cross-layer or intermittent debugging: task death, worker crashes, live-verification failures | Opus 5 (`investigator`) diagnoses, Sonnet 5 (`builder`) repairs from the diagnosis | `xhigh` |
| Ordinary fix or refactor plus its scoped tests; focused review of a bounded diff | Sonnet 5 (`builder`); Opus 5 (`reviewer`) for the review pass | `medium` |
| Records and docs: PROGRESS.md paragraphs, `build_history/` records, RISKS.md rows | Sonnet 5 | `medium` |
| Read-only *locating*: finding code, test inventory, dependency mapping | Sonnet 5 | `low`–`medium` |
| Read-only *explaining*: how a mechanism works, tracing either flow across layers, which sites enforce an invariant | Opus 5 | `high` |
| Mechanical work: `ruff format`, lockfile regeneration, exact renames, log extraction | Haiku 4.5 | n/a |

- Start at `high` when classification is uncertain; escalate to `xhigh` only on
  a matching row or after a focused pass leaves constraints unresolved. `max`
  only by explicit request, for one hard problem after `xhigh` fell short.
- Locating and explaining get asked in the same read-only register and are not
  the same job. "Where is X" is cheap; "how does X work", "why did this break",
  and "does this violate a stop line" are the cross-layer and spec-reconciliation
  rows wearing a question mark. Classify on what answering costs, not on whether
  the session will write code.
- Never let Haiku or a cheap pass own verification for a milestone, a stop-line
  judgment, or a durable-contract change. Whoever owns the change owns its
  verification — a cheaper model is not a saving if its output needs a second
  Opus pass.
- Subagents inherit the parent's model unless the `model` parameter overrides
  it. The three-tier split is enforced through those overrides: `builder` runs
  on `sonnet` (the implementer — every Edit/Write/commit); `Plan`,
  `investigator`, and `reviewer` run on `opus` (the spec/reasoning engine —
  design, diagnosis, review; read-only or plan-only, never a commit). Run
  read-only exploration on Sonnet 5, keep spawn counts at one, and hand each a
  self-contained packet (paths, invariants, commands, acceptance criteria)
  rather than session history.
- The workflow's test gates are real acceptance criteria, not self-verification
  prompting: run them, and do not add extra double-checking passes on top.
