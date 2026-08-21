"""The citation checker that stands between a drafted memo and the workspace (§6.2).

A draft is inert prose, and this module's whole job is to keep it inert and
checkable. It verifies; it never promotes. Four of its five checks are about
what the draft *is* — it carries the no-authority header, it is not about this
phase, it lands under `governance_drafts/`, it is not enormous — and the fifth
is the one the spec cares about most: every `[record:...]` citation must resolve
to a real `events` or `memories` row, so a memo cannot cite evidence that was
never recorded.

`[value:...]` citations are collected as warnings rather than errors. The
infrastructure that recomputes a metric from its receipts is not built yet, and
a check that cannot fail would turn "this number was verified" into a confident
wrong claim the first time one was wrong. Until the recomputation exists, a
value citation is reported as unverified and never as verified.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from harness.config import ReflectionSettings
from harness.store import reflection
from harness.store.db import Database

DRAFT_HEADER = "STATUS: MODEL DRAFT — NO AUTHORITY"
DRAFT_DIRECTORY = "governance_drafts"

# §9: no drafts about this phase's own scope, watches, or verifier. These names
# are refused here rather than at the `governance_drafts` CHECK constraint so the
# refusal arrives as a named self-referential error and not a database fault.
SELF_REFERENTIAL_KINDS = frozenset(
    {"reflection_memo", "watch_note", "verifier_note", "governance_scope_memo"}
)

_RECORD_CITATION = re.compile(r"\[record:([A-Za-z0-9_-]+)\]")
_VALUE_CITATION = re.compile(r"\[value:([^\]]+)\]")


@dataclass(frozen=True, slots=True)
class VerifyResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _relative_draft_path(workspace_root: Path, target_path: Path) -> str | None:
    """Return the path relative to the drafts directory, or None if it escapes it."""
    drafts_root = (workspace_root / DRAFT_DIRECTORY).resolve()
    resolved = target_path.resolve()
    try:
        relative = resolved.relative_to(drafts_root)
    except ValueError:
        return None
    return str(relative)


def verify_draft(
    database: Database,
    *,
    content: str,
    kind: str,
    workspace_root: Path,
    target_path: Path,
    max_bytes: int,
) -> VerifyResult:
    """Check one composed draft against every §6.2 condition, collecting all failures.

    Every check runs even after one fails: a composer that is told about one
    broken citation at a time re-composes once per citation.
    """
    errors: list[str] = []
    warnings: list[str] = []

    if content.splitlines()[:1] != [DRAFT_HEADER]:
        errors.append(f"draft must open with the header line: {DRAFT_HEADER!r}")

    if kind in SELF_REFERENTIAL_KINDS:
        errors.append(f"self-referential draft kind is refused: {kind}")
    elif kind not in reflection.DRAFT_KINDS:
        errors.append(f"unknown draft kind: {kind}")

    if _relative_draft_path(workspace_root, target_path) is None:
        errors.append(
            f"draft path must resolve under {workspace_root / DRAFT_DIRECTORY}: {target_path}"
        )

    size = len(content.encode("utf-8"))
    if size > max_bytes:
        errors.append(f"draft is {size} bytes, over the {max_bytes} byte limit")

    cited = _RECORD_CITATION.findall(content)
    for record_id in reflection.unresolved_record_ids(database, cited):
        errors.append(f"citation resolves to no record: [record:{record_id}]")

    for value in _VALUE_CITATION.findall(content):
        warnings.append(f"value citation is not yet independently recomputed: [value:{value}]")

    return VerifyResult(ok=not errors, errors=errors, warnings=warnings)


def compose_and_verify(
    database: Database,
    *,
    content: str,
    kind: str,
    watch_id: str | None,
    workspace_root: Path,
    target_path: Path,
    settings: ReflectionSettings,
    trace_id: str,
    after_change: reflection.InjectionHook | None = None,
) -> reflection.GovernanceDraft:
    """Verify a draft, record the outcome, and write the file only if it passed.

    The row and its `draft_composed` event commit before the file exists, per
    §5.1: an inventory naming a file that is not there is recoverable, a file no
    inventory names is a governance document nobody knows the machine wrote.
    A rejection records `draft_rejected` and leaves no file at all.
    """
    # Two refusals to compose at all, distinct from a draft that was composed and
    # then rejected: neither can be recorded as a row, and a rejected row filed
    # under a substituted kind would misname what the machine tried to write.
    if kind in SELF_REFERENTIAL_KINDS or kind not in reflection.DRAFT_KINDS:
        raise ValueError(f"refusing to compose a draft of kind: {kind}")
    open_drafts = reflection.open_draft_count(database)
    if open_drafts >= settings.max_open_drafts:
        raise ValueError(
            f"composition refused: {open_drafts} drafts already await the operator "
            f"(max_open_drafts = {settings.max_open_drafts})"
        )

    result = verify_draft(
        database,
        content=content,
        kind=kind,
        workspace_root=workspace_root,
        target_path=target_path,
        max_bytes=settings.draft_max_bytes,
    )
    relative = _relative_draft_path(workspace_root, target_path)
    # A path that escaped the drafts directory is already an error above, so the
    # row records what was asked for rather than a path that was never legal.
    workspace_path = relative if relative is not None else str(target_path)

    draft = reflection.record_draft(
        database,
        kind=kind,
        watch_id=watch_id,
        workspace_path=workspace_path,
        status="composed" if result.ok else "rejected",
        trace_id=trace_id,
        after_change=after_change,
    )
    if result.ok:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(content, encoding="utf-8")
    return draft
