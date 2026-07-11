# M3 Verification — Context assembly + router + tools

- **Verified:** 2026-07-11
- **Commit verified:** `3866822 M3: context routing and read-only tools`
- **Suite state at verification:** 30 passed; after revisions 32 passed; `ruff check` and `ruff format --check` clean
- **Verdict:** complete and correct **after revisions** (`946fe53`)

## Method

Line-by-line review of `harness/context/assemble.py`,
`harness/router/rules.py`, `harness/tools/{gateway,builtin,registry}.py`,
and the M3 changes to `harness/api/app.py` and `harness/store/sessions.py`,
checked against BUILD_SPEC §6.1 steps 2–6, §6.7, §4 config defaults, and the
drop-priority order of design doc §6.2. One behavior was probed empirically
beyond the tests (see finding 3).

## Acceptance criteria (BUILD_SPEC §8, M3)

| Criterion | Evidence |
|---|---|
| Block order test passes byte-exactly on a fixture | `test_context_block_order_is_byte_exact` — asserts the exact message list and a byte-exact joined rendering of all six blocks |
| Overflow drops blocks in priority order and NEVER the current request | `test_overflow_drops_low_priority_blocks_and_never_current_request`; admission follows design §6.2 order (observations, core, turns, retrieval, summary); request cost reserved at `max(actual, current_request_reserved)` |
| Path-escape attempts (`../`, symlink, absolute) denied with events | `test_path_escape_is_denied_and_audited` (parametrized `../`, absolute), `test_symlink_escape_is_denied_and_audited` — each asserts a `tool_denied` event with `reason: path_denied` |
| One-tool-round limit enforced | `test_chat_executes_at_most_one_tool_round` — the post-tool call is deliberately plain chat, so a second tool call is structurally impossible |

## Additional checks

- Router is rules-only (no model call) and matches §6.1 defaults; structured
  output requested only when `candidate_tools` is non-empty.
- 3 s deadline, 200 KB output cap with `truncated` flag, and argument-schema
  validation via a dependency-free JSON-schema subset (allowlist respected).
- `_resolve_path` rejects absolute paths, `..` components, and any symlink
  component, then re-checks canonical containment after `resolve()`.
- §4 `[context]` and `[workspace]` config defaults shipped verbatim.
- Session+turns loading is one read transaction (`load_with_turns`).

## Findings

1. **Fixed.** In both budget passes, a turn that did not fit was skipped
   while iteration continued, so an older turn could be kept after a newer
   one was dropped — leaving a gap mid-history. Spec-compliant but
   incoherent under pressure.
2. **Fixed.** `M3_IMPLEMENTATION.md` was untracked (the milestone commit
   omitted it, unlike M1's equivalent).
3. **Fixed (pinned).** `search_files` containment silently relied on
   `pathlib.rglob` not descending into symlinked directories. Verified
   empirically on the project's Python 3.12: a symlinked directory pointing
   outside the workspace is not traversed and the symlink entry itself is
   filtered — safe as built, but unpinned against stdlib behavior changes.

## Revisions made during verification (commit `946fe53`)

- `assemble.py`: turn admission now stops at the first non-fitting turn in
  both the category pass and the shared-budget pass, so surviving history is
  always a contiguous newest suffix.
- New regression test `test_overflow_keeps_history_a_contiguous_newest_suffix`;
  confirmed it fails against the pre-fix code (via stash) and passes after.
- New test `test_search_files_does_not_follow_directory_symlinks` pinning
  the rglob no-follow behavior so a stdlib change fails loudly.
- `M3_IMPLEMENTATION.md` committed; DECISIONS.md and PROGRESS.md updated to
  describe the contiguous-suffix semantics and new test count.
