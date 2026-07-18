# Agent Shell Visual Polish

## Purpose

Bring the interactive shell's presentation up to the standard of contemporary agent CLIs — clear
visual hierarchy, live progress context, and readable answers — without changing any server
authority, confirmation rule, disclosure content, or task durability. This is post-M16 interface
refinement, not M17 or Phase 4 Part II.

## Implementation

- A boxed startup banner shows the product name and workspace once; the hint line names `/help`
  and the ctrl-c behavior. Input uses a colored `❯` prompt in the shell, `run`, questions, and
  confirmations.
- The transient spinner now includes the active step description while working and a live elapsed
  seconds counter with a detach hint (`Working · Draft a summary… (12s · ctrl-c to detach)`),
  built by a pure `_pulse_text` helper. The pulse is budgeted to one terminal row — the step
  description shrinks first, then the hint drops — and `Console.pulse` independently truncates any
  overflowing text, because a wrapped pulse breaks the carriage-return repaint and would leave a
  stale line behind on every poll.
- Final answers pass through a bounded stdlib renderer: `#` headings become bold lines, `-`/`*`
  bullets become `•` with hanging-indent wrapping, numbered lists keep their markers, `**bold**`
  becomes ANSI bold, and fenced code renders dim and verbatim. Wrapping respects the terminal
  width clamped to 56–100 columns. Completed tasks are answered under a `✳ Nous` header.
- Overwrite and external confirmations render as titled boxes. The external frame shows the
  human tool label, provider, exact host, and outbound data categories from the durable
  disclosure row; the overwrite frame shows the path and byte delta. Approval hints move to one
  dim line and the reply is a single `❯` prompt. Contents and external arguments remain unprinted.
- `/tasks` rows add a compact relative age (`4d ago`) from `created_at`; `/help` aligns commands
  in two colored columns. Ctrl-c at the shell prompt warns once and quits on the second press;
  ctrl-c during a watch keeps the existing detach/cancel choice with clearer wording.

## Boundaries

No dependency was added; rendering is stdlib (`re`, `shutil`, `textwrap`, `datetime`) plus ANSI
escapes. The HTTP task API, JSON subcommands, confirmation semantics, privacy rules for file
contents and external arguments, and the durable task model are unchanged.
