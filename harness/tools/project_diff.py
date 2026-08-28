"""`project_diff` — the model's view of what it has changed, Phase 13 §6.5, §9.

Zero-argument, read-only: `arguments` is always `{}` (the parameter exists
only because `ToolHandler = Callable[[Path, dict[str, Any]], Any]`). No
branch name, base commit, root path, or glob reaches model context or tool
output — §9 forbids it, and the empty schema is what makes that checkable
rather than argued.

Both `vcs.working_diff` and `vcs.working_patch` are fixed-argv, no-model-input
git calls (§6.5); this handler only shapes their output into the three fields
a model needs: what changed, the stat, and the porcelain status (the only
field that lists a file the task newly created — `git diff HEAD` omits it).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from harness.tools import vcs
from harness.tools.registry import ToolRegistry, ToolSpec

# Comfortably under `output_limit_bytes` so the gateway's own cap never
# replaces the whole result with a `{"preview": …}` prefix.
_PATCH_MAX_BYTES = 120_000


def project_diff(root: Path, arguments: dict[str, Any]) -> dict[str, object]:  # noqa: ARG001
    """`arguments` is always `{}`; the schema is closed and takes no fields."""
    try:
        diff = vcs.working_diff(root)
        patch, truncated = vcs.working_patch(root, max_bytes=_PATCH_MAX_BYTES)
    except vcs.GitUnavailable as error:
        # Never let the message escape: `vcs._git` puts up to 200 characters
        # of git stderr into it, and that text carries absolute paths. A
        # missing work tree is not something the caller can correct, so this
        # is not a `TOOL_INPUT_REASONS` entry (tests/unit/CLAUDE.md
        # invariant 13) — it falls through `gateway._fail` to
        # `execution_error`, which is the right classification.
        raise RuntimeError("project_diff_unavailable") from error
    result: dict[str, object] = {
        "changed_files": diff.changed_files,
        "stat": diff.stat,
        "status": diff.porcelain,
        "patch": patch,
    }
    if truncated:
        result["truncated"] = True
    return result


def register_project_diff(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            tool_id="project_diff",
            description=(
                "Show what has changed in the working tree since this task started: the "
                "unified patch at output.patch, the per-file stat at output.stat, and the "
                "porcelain status at output.status (the only field that lists files you newly "
                "created — the patch alone omits them). output.changed_files counts the files "
                "involved. Takes no arguments."
            ),
            input_schema={"type": "object", "additionalProperties": False, "properties": {}},
            handler=project_diff,
            # Must exceed vcs._TIMEOUT_S (30s), since this calls it twice.
            timeout_s=35.0,
            output_limit_bytes=200_000,
            receipt_class="transactional",
            side_effect_level="none",
            confirmation_policy="not_required",
            parallel_safe=True,
        )
    )
