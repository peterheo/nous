# Agent Arrow-Key Approval Selection Verification

- **Verified:** 2026-07-20
- **Focused tests:** `pytest -q tests/test_shell_polish.py tests/test_agent_ui.py tests/test_prompt_history.py` → 41 passed
- **Changed-file lint:** `ruff check harness/cli/agent_ui.py tests/test_shell_polish.py` → clean
- **Changed-file format:** `ruff format --check harness/cli/agent_ui.py tests/test_shell_polish.py` → clean
- **Verdict:** interactive approvals use arrow-key selection with a safe default; legacy input paths remain compatible

## Acceptance Evidence

| Criterion | Evidence |
|---|---|
| Up selects approval | regression sends Up + Enter and observes the confirmation POST |
| Enter is safe | regression sends Enter and observes no confirmation POST |
| Down selects cancellation | regression sends Down + Enter and observes the cancellation POST |
| Number fallback remains | existing numeric approval and detach regressions still pass with non-TTY output |
| Terminal cleanup | pseudo-terminal regression reads a real Up sequence and proves the saved terminal mode is restored |

## Broader-Suite Note

The full repository suite was attempted. It reached the pre-existing M11 write-recovery test
`test_overwrite_waits_for_exact_confirmation`, where the file write completed but its action receipt
reported `timeout` instead of `completed`; the run then stalled during teardown. That path does not
import or exercise the CLI menu. The focused shell/UI/history suite is fully green.
