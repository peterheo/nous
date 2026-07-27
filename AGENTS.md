# Codex Cost and Quality Optimization

## Directions

Refer to CLAUDE.md for project-wide guidance and overview.

## Files Changed

### 1. Global Codex configuration

File:

~/.codex/config.toml

On this machine:

/root/nous/.codex/config.toml

Configured as follows:

approvals_reviewer = "auto_review"

model = "gpt-5.6-sol"

model_reasoning_effort = "medium"

plan_mode_reasoning_effort = "high"

model_auto_compact_token_limit = 160000

model_auto_compact_token_limit_scope = "total"

tool_output_token_limit = 6000

[agents]

max_threads = 1

max_depth = 1

interrupt_message = false

[features]

multi_agent = true

fast_mode = false

memories = false

apps = false

plugins = false

remote_plugin = false

plugin_sharing = false

Why:

- Sol Medium remains strong enough for complex implementation and integration.

- Plan Mode may use High, but never automatically Max, xHigh, or Ultra.

- Compaction at 160,000 tokens prevents every later turn from carrying an enormous context.

- Tool output is limited so logs, diffs, and test output do not permanently inflate the prompt.

- Only one child agent can exist at a time.

- Child agents cannot create additional children.

- Fast Mode is disabled because it consumes substantially more credits.

- Memories, apps, and plugins are disabled to prevent unnecessary persistent context and tool schemas.

———

### 2. Global behavioral policy

File:

~/.codex/AGENTS.md

On this machine:

/root/nous/.codex/AGENTS.md

This file contains the rules that TOML cannot enforce by itself:

## Delegation and cost policy

- Use Sol medium as the stable root model.

- Planning may use at most high reasoning.

- Do not automatically use max, xhigh, ultra, fast, or priority.

- Do not spawn subagents for ordinary exploration, implementation, tests,

documentation, configuration, or formatting.

- A root session may create at most one child thread.

- Reuse the same child instead of spawning additional children.

- Every spawn_agent call must explicitly use fork_turns="none".

- Never give a child the complete parent conversation.

- Give children a small, self-contained evidence packet containing only the

relevant paths, symbols, invariants, commands, and acceptance criteria.

- Children must not spawn children.

- Do not repeatedly reread unchanged files, rerun broad tests, or repeat reviews

without a concrete failure or new finding.

- Keep the root model and reasoning effort stable inside a long-running thread.

- Use targeted searches, bounded file sections, and concise tool output.

- Start a fresh session after completing a coherent major work stage.

### Task-specific model and effort policy

Treat model and effort as session-level choices. Do not switch them repeatedly
inside an accumulated thread. If a later stage genuinely needs a different
setting, finish the current coherent stage and start a fresh, narrowly scoped
session.

Use the lowest effort that reliably satisfies the task. Increase effort for
ambiguity, interacting invariants, security consequences, or difficult
verification—not merely for file count or output length.

| Project task | Model | Effort | Use when |
| --- | --- | --- | --- |
| Ordinary feature work, bug fixes, behavioral tests, and refactors | `gpt-5.6-sol` | `medium` | Default for implementation. It is appropriate for multi-file changes, tool use, and normal integration reasoning. |
| Architecture, milestone planning, spec reconciliation, and gate analysis | `gpt-5.6-sol` | `high` | The work must reconcile normative specs, entry gates, stop lines, transaction contracts, or several competing constraints. Plan Mode uses this tier. |
| Persistence, concurrency, orchestration, security, approvals, egress, secrets, grants, schedules, or destructive-data paths | `gpt-5.6-sol` | `high` | A subtle error could violate a durable contract, cross a trust boundary, or corrupt state. Use for the owning implementation or correctness review, not automatically for every nearby edit. |
| Difficult debugging and incident/root-cause analysis | `gpt-5.6-sol` | `high` | The failure is intermittent, cross-layer, state-dependent, or remains unexplained after one focused Medium pass. |
| Focused code review | `gpt-5.6-sol` | `medium` | The diff is bounded and the relevant invariants and acceptance criteria are explicit. |
| Final milestone, release, security, or cross-system review | `gpt-5.6-sol` | `high` | The review owns final correctness across multiple components or high-impact boundaries. |
| Repository orientation, read-heavy investigation, dependency mapping, test inventory, and evidence collection | `gpt-5.6-terra` | `low` for a direct lookup; otherwise `medium` | Use only in a fresh, bounded session or the single permitted read-heavy child. Return concise evidence rather than architectural conclusions. |
| Straightforward low-risk maintenance | `gpt-5.6-terra` | `medium` | A fresh session has explicit acceptance criteria and the task does not touch normative specs, durable state, concurrency, security, or integration contracts. Examples include local documentation improvements and a well-scoped nonbehavioral cleanup. |
| Mechanical extraction, classification, formatting, or exact transformation | `gpt-5.6-luna` | `low` | The operation is repeatable, easily checked, and requires no architectural or semantic judgment. Never use Luna for final correctness review or for persistence, concurrency, security, integration, or governance work. |

Escalation rules:

- Start with Sol Medium whenever classification is uncertain.
- Raise Sol from Medium to High only when the task matches a High row or a
  focused Medium attempt exposes unresolved interacting constraints.
- Do not automatically use `xhigh` or `max`. Use `xhigh` only with explicit
  user approval for an exceptional quality-first task after High is
  insufficient or a representative evaluation shows a meaningful gain. Use
  `max` only by explicit user request for the hardest single-agent problem.
- Do not use Ultra for this project. Ultra delegates automatically and
  conflicts with the one-child, no-full-history policy and the configured
  `max_threads = 1`.
- Do not use Fast or Priority processing automatically.
- A cheaper model is not appropriate when its output would merely require a
  second Sol pass. The model selected for an owning implementation or review
  remains responsible for verification.

### The most important rule

Every child-agent call must use:

{

"fork_turns": "none"

}

Without this value, a child may receive the entire accumulated parent conversation.

A correct child request looks like:

{

"task_name": "bounded_review",

"fork_turns": "none",

"message": "Review only src/store.rs and src/validator.rs. Check atomic publication and truncation handling. Return concise findings with exact paths and line numbers."

}

The child receives only that small task packet, not:

- the complete chat history;

- previous plans and discussions;

- unrelated files;

- complete test logs;

- the parent’s full 100,000–200,000-token context.

fork_turns="none" cannot currently be configured as a universal TOML default. It therefore has to be enforced through ~/.codex/AGENTS.md and explicitly supplied on every spawn_agent call.

———

### 3. Repository-specific configuration

Codex projects can contain:

<repository>/.codex/config.toml

<repository>/AGENTS.md

Repository settings may override or supplement global settings. Therefore, every active repository was checked for conflicting values.

Any existing project configuration should either omit the global cost settings and inherit them, or use the same limits:

model = "gpt-5.6-sol"

model_reasoning_effort = "medium"

plan_mode_reasoning_effort = "high"

model_auto_compact_token_limit = 160000

model_auto_compact_token_limit_scope = "total"

tool_output_token_limit = 6000

[agents]

max_threads = 1

max_depth = 1

interrupt_message = false

Search for conflicting local configurations with:

find ~ -path '*/.codex/config.toml' -print

rg 'model_reasoning_effort|max_threads|max_depth|compact|fast_mode' \

--glob 'config.toml' ~

Old configurations inside backup directories matter only if Codex is launched from those directories. Do not modify archival backups unless losing their historical configuration is acceptable.

———

### 4. Global Codex directory audit

The following directory was audited:

~/.codex/

Checked for:

- forgotten custom agent profiles in ~/.codex/agents/;

- obsolete model instruction files;

- custom model catalogs;

- MCP servers;

- plugins and plugin synchronization data;

- memory files;

- outdated configuration backups;

- unexpected background processes;

- oversized skills or automatically injected context.

Unnecessary custom configuration and stale extension data were removed. Built-in system skills were retained because they are small and only used when relevant.

Session files, logs, and SQLite databases were not deleted solely to reduce usage. They consume disk space but are not automatically inserted into every new prompt. They mainly become relevant when an old

session is resumed.

———

### 5. Operational policy

The optimized workflow is:

One stable Sol Medium root

+ Plan Mode at most High

+ normally no subagent

+ at most one child when independent review is genuinely valuable

+ every child uses fork_turns="none"

+ no child-of-child spawning

+ targeted searches and tests

+ one implementation pass

+ one owning verification pass

+ a fresh session after a completed major stage

Do not continuously switch Sol, Terra, and Luna inside an accumulated root session. Model and reasoning changes can reduce prompt-cache reuse.

Terra may be used for a fresh, bounded, read-heavy child only when the runtime visibly confirms the selected child model. Luna should only perform precisely mechanical extraction, never architecture,

persistence, concurrency, security, integration, or final correctness review.

———

### 6. Applying and verifying the configuration

Start a completely new Codex session after changing these files. Existing sessions may retain their old context and runtime configuration.

Verify with:

codex --version

codex mcp list

codex doctor --json

Also confirm that the active spawn_agent schema exposes fork_turns. The intended result is not merely “use a cheaper model,” but to eliminate the main multiplier:

large parent context

× multiple child agents

× full-history inheritance

× repeated reasoning and tool rounds
