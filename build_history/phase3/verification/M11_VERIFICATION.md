# M11 Verification — Reversible Writes and Confirmation Gates

- **Verified:** 2026-07-13
- **Commit verified:** `78a0b6b M8–M12: bounded agent loop, reversible writes, crash recovery, agent gates`
- **Milestone cases:** `pytest -q tests/m11` → 5 passed (one path test has two parameters)
- **Current full suite:** 167 passed, 2 live tests deselected; Ruff lint/format clean
- **Verdict:** complete; local write is reversible, contained, and exactly confirmed

## Method

Reviewed `tools/write.py`, gateway path policy, loop write preparation/execution, task-store
dispatch/completion/confirmation transactions, startup reconciliation, M11 tests, and M12
confirmation/crash scenarios against Phase 3 §6.5 and §8 M11.

## Acceptance Criteria

| Criterion | Evidence |
|---|---|
| Writes remain inside workspace | `test_write_file_reuses_workspace_escape_policy` covers parent and absolute escapes; M3 symlink corpus applies through the same gateway |
| Prior content and confirmation decision are captured with dispatch | `test_overwrite_waits_for_exact_confirmation` asserts stored prior bytes and unchanged target before approval |
| Over-cap target/content is refused | `test_write_file_enforces_utf8_byte_cap_at_gateway`; prior-state cap is enforced in `_prepare_write()` |
| Replay does not rewrite | dispatch idempotency returns the existing action; completion is no-op after `pending` |
| Overwrite cannot execute without bound confirmation | overwrite test plus M12 overwrite scenario; confirmation event carries action and argument hash |
| Changed arguments re-gate | execution resumes only the stored pending action; a changed argument set has a different hash/action and cannot reuse confirmation |
| Crash after write reconciles exactly once | `test_pending_write_reconciles_from_intent_hash_without_reexecution` and both M12 crash variants |
| Unmet side-effect criteria prevent dispatch | M9 unverifiable-plan test and loop precondition checks |

## Additional Checks

- Receipts contain metadata/hash, not prior or new file contents.
- New-file prior state is the reversible `exists=false` marker.
- Running-tool cancellation discards the result; confirmation-only waits cancel immediately.
- Post-M12 goal intent removes `write_file` from advice/recall plan schemas.

## Findings

The filesystem cannot participate in a SQLite transaction. The intent-hash protocol is therefore
the authoritative reconciliation mechanism for the single unavoidable seam; the crash matrix proves
both possible observations.

## Revisions Made During Verification

None to M11 itself. Goal-scoped tool offering was added later in M9's planning boundary and further
reduces exposure without changing write semantics.
