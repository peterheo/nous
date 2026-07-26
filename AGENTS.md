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
