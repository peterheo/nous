"""Startup tips shown once on the banner. The corpus is load-bearing
documentation: a tip naming a command that does not exist is a defect, and
`tests/unit/test_cli_console.py` enforces it."""

from __future__ import annotations

import random

TIPS: tuple[str, ...] = (
    # --- shell commands ---
    "/tasks lists your recent tasks, newest first, with the ids /watch takes.",
    "/watch <task-id> re-attaches to any durable task, including one started in another terminal.",
    "/cancel <task-id> requests cancellation; the task settles itself on its next tick.",
    "/status shows the API connection, model, workspace, session, and how many tasks are active.",
    "/new starts a fresh conversation — without it, relaunching the shell continues your last one.",
    "/wrong <note> files the task you just watched on the fix list.",
    "/wrong action:<id> <note> marks a single tool call instead of the whole task.",
    "/clear repaints the screen and the banner; it does not end the conversation.",
    "/quit leaves the shell, and every durable task keeps running without you.",
    "/verbose cycles full, compact, and quiet detail; hidden tool calls are still counted.",
    "/sessions lists recent conversations, newest first; /resume <number> switches to one.",
    "/resume takes a number from /sessions, or a session id.",
    # --- keybindings ---
    "Up and down walk your prompt history; it persists in ~/.nous_history between sessions.",
    "Tab completes slash commands, but only as the first word of the line.",
    "Ctrl-C while a task runs offers detach or cancel — detaching leaves it running.",
    "Ctrl-C twice at the prompt quits the shell; once just clears the line.",
    "At a confirmation gate, up/down move and enter confirms; y, n, c and 1-3 work too.",
    "Ctrl-D at the prompt leaves the shell exactly as /quit does.",
    # --- tasks ---
    "Tasks are durable: closing the terminal does not stop one, and /watch picks it back up.",
    "Any tool call that leaves this machine stops for your confirmation first.",
    "Overwriting an existing file always asks, and shows the old and new sizes before you answer.",
    "A task that needs something from you waits for it — it never guesses and moves on.",
    "The plan redraws as it goes: check mark done, filled dot active, hollow dot pending.",
    'nous run "<goal>" starts one task and follows it without opening the shell.',
    "nous list --status running prints the live task queue as JSON, for scripts.",
    # --- memory ---
    'python -m harness.cli.memory search "<text>" searches durable memory from a shell.',
    "python -m harness.cli.memory pin <memory-id> keeps a fact in every prompt; --off unpins it.",
    "python -m harness.cli.memory core prints the core block exactly as the model receives it.",
    "python -m harness.cli.memory core-pending lists core edits awaiting you; core-approve accepts them.",
    "python -m harness.cli.memory provenance <memory-id> shows where a remembered fact came from.",
    # --- chat and configuration ---
    "python -m harness.cli.chat is the plain chat REPL: one turn at a time, no task loop.",
    "nous --no-color drops every ANSI code, which is what you want in a log or a pipe.",
    "NOUS_CONFIG points the nous command at a config.toml from any working directory.",
)


def random_tip(*, rng: random.Random | None = None) -> str:
    return (rng or random).choice(TIPS)
