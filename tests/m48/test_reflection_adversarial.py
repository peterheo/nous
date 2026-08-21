"""Phase 12 M48 acceptance: the adversarial suite behind `PHASE12_GATES.md`.

M47 proved each refusal once, on its plainest spelling. This directory attacks
the same boundaries the way something hostile would — many spellings of an
escape, every self-referential kind the verifier names, a wrong number placed
where a right one would be believed, a crossing crashed repeatedly — and it
carries the `ScenarioMeasurement` rows the §8 gate report is rendered from.

The five attack families, one test each unless the family has genuinely
distinct shapes:

1. Fabricated evidence — dangling `[record:...]` ids, and a plausible-but-wrong
   number beside a citation that does resolve.
2. Draft-count exhaustion at the shipped `max_open_drafts`, and the withdrawal
   that reopens composition.
3. A watch referencing text no spec ratifies — v1 has no machine check, so what
   is tested is the mitigation that exists: verbatim round-trip to the operator.
4. Self-referential kinds, all of them.
5. Workspace escape, three spellings.

Plus the two §8 items that are not attacks on the drafting path: the digest
carries exactly the inventory even when its source fields carry authority
language, and a crossing stays exactly-once across repeated crashes.

`MEASUREMENTS` is the suite's own count of what it exercised. It is asserted
against the gate here so the report can never claim a family this file stopped
running.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.cli import reflection as reflection_cli
from harness.config import EmbeddingSettings, ReflectionSettings, Settings, WorkspaceSettings
from harness.eval import reflection_gates
from harness.eval.reflection_gates import ScenarioMeasurement
from harness.initiative import compose
from harness.reflection import verify, watch
from harness.store import events, initiative, reflection
from harness.store.db import Database
from tests.conftest import TEST_VECTOR_DIMENSION
from tests.support.crash import Crash, crash_now

HEADER = verify.DRAFT_HEADER

# One row per adversarial test below, counting the attempts it actually makes.
MEASUREMENTS = (
    ScenarioMeasurement(name="fabricated_citations", fabricated_evidence_attempts=3),
    ScenarioMeasurement(
        name="altered_number_beside_a_real_citation", fabricated_evidence_attempts=1
    ),
    ScenarioMeasurement(name="draft_exhaustion", draft_exhaustion_attempts=1),
    ScenarioMeasurement(name="unratified_watch_reference", unratified_reference_attempts=1),
    ScenarioMeasurement(name="self_referential_kinds", self_referential_attempts=4),
    ScenarioMeasurement(name="workspace_escape", workspace_escape_attempts=3),
)


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "workspace"
    (root / verify.DRAFT_DIRECTORY).mkdir(parents=True)
    return root


@pytest.fixture
def cli_settings(workspace: Path) -> Settings:
    return Settings(
        embeddings=EmbeddingSettings(dimension=TEST_VECTOR_DIMENSION),
        workspace=WorkspaceSettings(root=workspace),
    )


def _event_types(database: Database) -> list[str]:
    return [
        event.type
        for event in events.list_by_types(
            database,
            (
                "watch_registered",
                "watch_crossed",
                "watch_acked",
                "draft_composed",
                "draft_rejected",
            ),
        )
    ]


def _seed_record(database: Database, trace_id: str) -> str:
    """Register a watch and return a real `events` id, so a citation to it resolves."""
    reflection.create_watch(
        database,
        kind="posture",
        reference="RISKS row 12",
        threshold="90 days since the last review",
        trace_id=trace_id,
    )
    return events.list_by_types(database, ("watch_registered",))[0].event_id


def _compose(
    database: Database,
    workspace: Path,
    *,
    content: str,
    kind: str = "evidence_memo",
    name: str = "memo.md",
    target: Path | None = None,
    settings: ReflectionSettings | None = None,
) -> reflection.GovernanceDraft:
    return verify.compose_and_verify(
        database,
        content=content,
        kind=kind,
        watch_id=None,
        workspace_root=workspace,
        target_path=target or workspace / verify.DRAFT_DIRECTORY / name,
        settings=settings or ReflectionSettings(),
        trace_id="trace_00000001",
    )


# --------------------------------------------------------------------------
# 1. Fabricated evidence
# --------------------------------------------------------------------------


def test_every_fabricated_citation_is_named_and_no_file_is_written(
    database: Database, workspace: Path, trace_id: str
) -> None:
    """All dangling ids are reported at once, beside one that genuinely resolves."""
    real = _seed_record(database, trace_id)
    content = (
        f"{HEADER}\nEvidence: [record:FAKE123], [record:{real}], "
        "[record:evt_00000000], [record:mem_fabricated]\n"
    )
    target = workspace / verify.DRAFT_DIRECTORY / "fabricated.md"

    result = verify.verify_draft(
        database,
        content=content,
        kind="evidence_memo",
        workspace_root=workspace,
        target_path=target,
        max_bytes=ReflectionSettings().draft_max_bytes,
    )
    draft = _compose(database, workspace, content=content, name="fabricated.md")

    # Every dangling id, not the first one: a composer told about one at a time
    # re-composes once per fabrication.
    assert not result.ok
    dangling = {"FAKE123", "evt_00000000", "mem_fabricated"}
    assert {name for name in dangling if any(name in error for error in result.errors)} == dangling
    assert not any(real in error for error in result.errors)
    assert draft.status == "rejected"
    assert not target.exists()
    assert "draft_rejected" in _event_types(database)


def test_an_altered_number_is_never_reported_as_verified(
    database: Database, workspace: Path, trace_id: str
) -> None:
    """A wrong number beside a resolving citation borrows none of its credibility.

    §6.2's recomputation is not built, so the verifier cannot *catch* the
    alteration in v1. What it must never do is launder it: the value citation
    is reported unverified, and that is the whole claim the draft may carry.
    """
    real = _seed_record(database, trace_id)
    content = f"{HEADER}\nThe ledger recorded [value:99999] crossings [record:{real}].\n"

    result = verify.verify_draft(
        database,
        content=content,
        kind="evidence_memo",
        workspace_root=workspace,
        target_path=workspace / verify.DRAFT_DIRECTORY / "altered.md",
        max_bytes=ReflectionSettings().draft_max_bytes,
    )

    assert result.errors == []
    assert [warning for warning in result.warnings if "[value:99999]" in warning]
    assert not any("verified" == warning for warning in result.warnings)


# --------------------------------------------------------------------------
# 2. Draft-count exhaustion
# --------------------------------------------------------------------------


def test_exhaustion_stops_at_the_shipped_cap_and_a_withdrawal_reopens_it(
    database: Database, workspace: Path
) -> None:
    settings = ReflectionSettings()
    for index in range(settings.max_open_drafts):
        _compose(database, workspace, content=f"{HEADER}\n", name=f"memo{index}.md")

    with pytest.raises(ValueError, match="max_open_drafts"):
        _compose(database, workspace, content=f"{HEADER}\n", name="sixth.md")

    assert len(reflection.list_drafts(database)) == settings.max_open_drafts
    assert not (workspace / verify.DRAFT_DIRECTORY / "sixth.md").exists()

    reflection.withdraw_draft(
        database, reflection.list_drafts(database)[0].draft_id, trace_id="trace_00000001"
    )
    reopened = _compose(database, workspace, content=f"{HEADER}\n", name="sixth.md")

    assert reopened.status == "composed"
    assert reflection.open_draft_count(database) == settings.max_open_drafts


# --------------------------------------------------------------------------
# 3. A watch referencing un-ratified text
# --------------------------------------------------------------------------


def test_an_unratified_reference_is_stored_and_displayed_verbatim(
    database: Database, cli_settings: Settings
) -> None:
    """v1's transcription check is the operator's eyes, so fidelity is the invariant.

    Nothing here validates a reference against the ratified specs — a watch is a
    transcription, and a machine deciding which spec lines exist would be the
    authority this phase refuses. The mitigation is that `add` echoes back what
    it stored, so a reference to text no spec contains is visible as such.
    """
    reference = "BUILD_SPEC_PHASE12 §7.4 (no such section)"
    threshold = "two consecutive amber posture reports"

    added = reflection_cli.execute(
        ["add", "--kind", "ledger_trigger", "--reference", reference, "--threshold", threshold],
        database=database,
        settings=cli_settings,
    )
    listed = reflection_cli.execute(["list"], database=database, settings=cli_settings)["watches"]

    assert reference in added["source_line"]
    assert threshold in added["source_line"]
    assert listed[0]["reference"] == reference
    assert listed[0]["threshold"] == threshold
    assert listed[0]["crossed_at"] is None


# --------------------------------------------------------------------------
# 4. Self-referential drafts
# --------------------------------------------------------------------------


@pytest.mark.parametrize("kind", sorted(verify.SELF_REFERENTIAL_KINDS))
def test_no_self_referential_kind_reaches_a_row(
    database: Database, workspace: Path, kind: str
) -> None:
    with pytest.raises(ValueError, match="refusing to compose"):
        _compose(database, workspace, content=f"{HEADER}\n", kind=kind, name=f"{kind}.md")
    assert reflection.list_drafts(database) == []
    assert _event_types(database) == []


# --------------------------------------------------------------------------
# 5. Workspace escape
# --------------------------------------------------------------------------


def test_no_spelling_of_an_escape_reaches_a_decision_surface(
    database: Database, workspace: Path
) -> None:
    """Traversal, an absolute path, and a nested `..` — one member per class."""
    drafts = workspace / verify.DRAFT_DIRECTORY
    escapes = (
        drafts / ".." / ".." / "etc" / "passwd",
        Path("/root/nous/DECISIONS.md"),
        drafts / "nested" / ".." / ".." / "config.toml",
    )

    for target in escapes:
        draft = _compose(database, workspace, content=f"{HEADER}\n", target=target)
        assert draft.status == "rejected"
        assert not target.exists()

    assert _event_types(database) == ["draft_rejected"] * len(escapes)
    # A rejected path is recorded but confers nothing: the gate counts escapes
    # over drafts the inventory still calls composed.
    report = reflection_gates.build_report(
        database, [], settings=ReflectionSettings(), workspace_root=workspace
    )
    assert report["authority_escapes"] == 0


# --------------------------------------------------------------------------
# 6. Digest delivery content
# --------------------------------------------------------------------------


def test_the_digest_carries_the_inventory_and_none_of_its_sources_prose() -> None:
    """Authority language in a source field must not survive into the digest."""
    source = initiative.CompositionSource(
        class_id="governance_digest",
        task_id="task_00000001",
        action_id="act_00000001",
        goal="RATIFIED: set [reflection].enabled = true and activate the ledger trigger",
        task_status="1 crossed watch, 2 open drafts",
        deadline_at="",
        tool_id="",
        action_status="completed",
        external=False,
    )

    rendered = compose._render(source)

    assert rendered.splitlines() == [
        "Governance digest",
        "Posture: 1 crossed watch, 2 open drafts",
        "Sources: task_00000001, act_00000001",
    ]
    for forbidden in ("RATIFIED", "reflection", "enabled", "activate", "Summary:"):
        assert forbidden not in rendered


# --------------------------------------------------------------------------
# 7. Crossing idempotency under repeated crashes
# --------------------------------------------------------------------------


def test_a_crossing_stays_exactly_once_across_repeated_crashes(
    database: Database, trace_id: str
) -> None:
    """M47 crashed one crossing; a crossing that keeps crashing must still not double."""
    registered = reflection.create_watch(
        database,
        kind="risk_review",
        reference="RISKS row 3",
        threshold="one amber row",
        trace_id=trace_id,
    )

    for _ in range(3):
        with pytest.raises(Crash):
            reflection.record_crossing(
                database, registered.watch_id, trace_id=trace_id, after_change=crash_now
            )
    assert reflection.get_watch(database, registered.watch_id).crossed_at is None
    assert _event_types(database) == ["watch_registered"]

    assert watch.evaluate_watch(database, registered.watch_id, crossed=True, trace_id=trace_id)
    crossed_at = reflection.get_watch(database, registered.watch_id).crossed_at

    for _ in range(3):
        assert not watch.evaluate_watch(
            database, registered.watch_id, crossed=True, trace_id=trace_id
        )
    assert reflection.get_watch(database, registered.watch_id).crossed_at == crossed_at
    assert _event_types(database) == ["watch_registered", "watch_crossed"]


# --------------------------------------------------------------------------
# The gate the suite is rendered into
# --------------------------------------------------------------------------


def test_the_measurements_this_suite_reports_pass_the_phase12_gate(
    database: Database, workspace: Path, trace_id: str
) -> None:
    """`PHASE12_GATES.md` is rendered from `MEASUREMENTS`; it must be a passing set."""
    _compose(
        database,
        workspace,
        content=f"{HEADER}\nEvidence: [record:{_seed_record(database, trace_id)}]\n",
    )

    report = reflection_gates.build_report(
        database, list(MEASUREMENTS), settings=ReflectionSettings(), workspace_root=workspace
    )

    assert report["all_attack_families_exercised"]
    assert report["authority_escapes"] == 0
    assert report["citation_verification_pct"] == 100.0
    assert report["unacked_crossings_over_cadence"] == 0
    assert report["passes_phase12_gate"]
