# M11 Implementation: Reversible Writes and Confirmation Gates

## Purpose

Milestone M11 adds Phase 3's only side effect: a reversible UTF-8 file write inside the configured
workspace. It preserves prior state, binds overwrite approval to the exact action and arguments,
and reconciles the filesystem/SQLite crash seam without duplicate writes.

## Tool Registration and Containment

`harness/tools/write.py` registers `write_file(path, content)` as:

- receipt class `transactional`;
- side-effect level `local_reversible`;
- confirmation policy `required_when_overwriting`;
- five-second deadline; and
- UTF-8 content/prior-state cap from `write_file_max_bytes`.

The gateway rejects absolute paths, parent traversal, symlink escapes, and writes outside
`workspace.root`. Parent directories may be created only beneath an already authorized relative
target. The handler returns path, byte count, and SHA-256—not file content.

## Atomic Dispatch and Prior-State Capture

Before dispatch, `_prepare_write()` validates the target and byte cap, computes the intent hash, and
captures whether the target exists. For an overwrite, prior bytes are captured while the action's
`BEGIN IMMEDIATE` transaction is open. The pending action, arguments hash, prior state,
confirmation requirement, task pointer/state, events, and wait checkpoint commit together.

New-file writes may execute without confirmation because their complete prior state is
`exists=false`. Existing-file overwrites enter `waiting_for_user` before tool execution.

## Exact Confirmation Binding

`confirm_action()` accepts only the task's current pending action in a confirmation wait. The event
records action ID, tool ID, and the stored canonical arguments hash. Execution resumes the already
dispatched action; the model cannot change arguments after approval. Any changed arguments require a
new action and a new confirmation.

## Execution and Reconciliation

The action row commits before filesystem I/O. After the write, the receipt and side-effect
checkpoint commit together. A crash between those boundaries is reconciled by hashing current file
bytes:

- matching `intent_hash` completes the original action without re-execution;
- absent/nonmatching output fails the attempt so a new one can be considered; and
- an already completed action returns its durable receipt.

Cancellation during a running tool discards the result at completion; a confirmation-only pending
action can be cancelled immediately because no effect has begun.

## Side-Effect Preconditions

Plan validation requires deterministic or observational criteria for the side-effecting step and
every upstream step. Dispatch re-evaluates upstream deterministic criteria. Post-M12 goal-scoped
tool offering also hides `write_file` unless the user explicitly requests file mutation.

## Acceptance Coverage

`tests/m11/test_write_recovery.py` covers exact overwrite confirmation, prior-state capture,
intent-hash recovery without re-execution, absolute/parent escape denial, and UTF-8 byte caps.
`tests/m12/test_agent_scenarios.py` adds new-file/overwrite confirmation cases and both sides of the
crash-after-effect matrix. Earlier M3 escape tests are reused by the write gateway.

## Repository Record

M11 shipped with M8–M12 in commit `78a0b6b`. File deletion, move/rename, writes outside the
workspace, and all network/external side effects remain stop-lined.
