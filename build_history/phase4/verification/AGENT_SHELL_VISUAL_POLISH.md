# Agent Shell Visual Polish Verification

- **Verified:** 2026-07-17
- **Focused UI tests:** `pytest -q tests/test_agent_ui.py` → 17 passed
- **Full offline Python suite:** 247 passed, 2 live tests deselected
- **Ruff lint and format:** 99 files clean
- **Visual check:** scripted color-on transcript (banner, plan, memory line, spinner text,
  external confirmation frame, markdown answer) rendered with correct box alignment and no
  raw `##`/`**` markers
- **Verdict:** presentation upgraded; privacy, confirmation, and durability behavior unchanged

## Acceptance Evidence

| Criterion | Evidence |
|---|---|
| Banner and workspace shown once | shell test asserts box borders, `Nous`, and `Workspace` |
| Markdown answers render cleanly | terminal test proves headings/bold markers are absent, bullets become `•`, code lines survive verbatim |
| Bullet wrap keeps hanging indent | `_answer_lines` unit test wraps a long bullet under its marker |
| Spinner carries context | `_pulse_text` test asserts verb, active step description, elapsed seconds, and detach hint |
| Spinner never wraps | width-budget test proves the pulse fits one row at 100/80/60/40/24 columns with a single ellipsis; a `COLUMNS=40` pulse test proves `Console.pulse` truncates arbitrary overflow |
| Confirmation frames | overwrite test asserts the titled box and `File RELEASE.md` row; external test asserts provider, exact host, and data categories |
| Secrets stay unprinted | overwrite test still proves old/new file contents are absent; external test still proves the reminder title is absent |
| Relative task age | `_age` unit test covers minute/hour/day buckets and bad input; `/tasks` row keeps ID and status |
| Ctrl-c safety | prompt test proves one interrupt warns and a second quits; watch interrupt still offers detach/cancel with the task ID |
| Durable semantics | confirmation POST, reply POST, cancel POST, and session reuse assertions unchanged from the prior suite |
