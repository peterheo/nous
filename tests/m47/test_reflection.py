"""Phase 12 M47 acceptance: watches, crossings, drafting, and the posture report.

The invariants this directory owns, one test each:

1. A watch is a transcription; the operator surface shows back the line it
   stored, and registering one is audited.
2. A crossing is stamped exactly once, and a crash mid-crossing leaves the
   watch uncrossed rather than half-crossed.
3. The posture report is computed from durable rows, and its cadence metric
   can actually fire.
4. A draft reaches the workspace only with the no-authority header and
   citations that resolve; every refusal is visible in the inventory and
   leaves no file.
5. Nothing the model can name — a self-referential kind, an escaping path, a
   sixth open draft — becomes a governance document.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from harness.cli import reflection as reflection_cli
from harness.config import EmbeddingSettings, ReflectionSettings, Settings, WorkspaceSettings
from harness.eval import reflection_gates
from harness.initiative import classes, compose
from harness.reflection import verify, watch
from harness.store import events, initiative, reflection
from harness.store.db import Database, transaction
from tests.conftest import TEST_VECTOR_DIMENSION
from tests.support.crash import Crash, crash_now

HEADER = verify.DRAFT_HEADER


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


def _any_event_id(database: Database) -> str:
    """A real `events` row id, so a citation to it must resolve."""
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
# Watches
# --------------------------------------------------------------------------


def test_watch_round_trips_through_the_operator_surface(
    database: Database, cli_settings: Settings
) -> None:
    """CRUD round-trip plus the §6.1 source-line display and its audit event."""
    added = reflection_cli.execute(
        [
            "add",
            "--kind",
            "ledger_trigger",
            "--reference",
            "PHASE4 §7 item C",
            "--threshold",
            "three consecutive amber posture reports",
        ],
        database=database,
        settings=cli_settings,
    )
    assert "PHASE4 §7 item C" in added["source_line"]
    assert "three consecutive amber posture reports" in added["source_line"]

    listed = reflection_cli.execute(["list"], database=database, settings=cli_settings)["watches"]
    assert [item["watch_id"] for item in listed] == [added["watch"]["watch_id"]]
    assert listed[0]["reference"] == "PHASE4 §7 item C"
    assert listed[0]["threshold"] == "three consecutive amber posture reports"
    assert listed[0]["crossed_at"] is None
    assert _event_types(database) == ["watch_registered"]


def test_a_crossing_is_stamped_exactly_once_and_survives_a_crash(
    database: Database, trace_id: str
) -> None:
    registered = reflection.create_watch(
        database,
        kind="posture",
        reference="RISKS row 12",
        threshold="90 days since the last review",
        trace_id=trace_id,
    )

    with pytest.raises(Crash):
        reflection.record_crossing(
            database, registered.watch_id, trace_id=trace_id, after_change=crash_now
        )
    assert reflection.get_watch(database, registered.watch_id).crossed_at is None
    assert _event_types(database) == ["watch_registered"]

    assert watch.evaluate_watch(database, registered.watch_id, crossed=True, trace_id=trace_id)
    crossed_at = reflection.get_watch(database, registered.watch_id).crossed_at
    assert crossed_at is not None

    assert not watch.evaluate_watch(database, registered.watch_id, crossed=True, trace_id=trace_id)
    assert reflection.get_watch(database, registered.watch_id).crossed_at == crossed_at
    assert _event_types(database) == ["watch_registered", "watch_crossed"]


# --------------------------------------------------------------------------
# Posture report
# --------------------------------------------------------------------------


def test_posture_report_counts_state_and_flags_a_stale_crossing(
    database: Database, workspace: Path, trace_id: str
) -> None:
    fresh = reflection.create_watch(
        database,
        kind="posture",
        reference="RISKS row 12",
        threshold="90 days",
        trace_id=trace_id,
    )
    stale = reflection.create_watch(
        database,
        kind="risk_review",
        reference="RISKS row 3",
        threshold="one amber row",
        trace_id=trace_id,
    )
    reflection.record_crossing(database, fresh.watch_id, trace_id=trace_id)
    reflection.record_crossing(database, stale.watch_id, trace_id=trace_id)
    # Age one crossing past the cadence. The metric is worthless if it cannot fire.
    old = (datetime.now(UTC) - timedelta(days=30)).isoformat().replace("+00:00", "Z")
    with transaction(database) as connection:
        connection.execute(
            "UPDATE governance_watches SET crossed_at = ? WHERE watch_id = ?",
            (old, stale.watch_id),
        )
    _compose(database, workspace, content=f"{HEADER}\nCited: [record:{_any_event_id(database)}]\n")

    settings = ReflectionSettings(posture_cadence_days=7)
    report = reflection_gates.build_report(
        database, [], settings=settings, workspace_root=workspace
    )

    assert report["watch_count"] == 2
    assert report["watch_counts_by_kind"] == {"ledger_trigger": 0, "risk_review": 1, "posture": 1}
    assert report["draft_counts_by_status"] == {"composed": 1, "rejected": 0, "withdrawn": 0}
    assert report["unacked_crossings"] == 2
    assert report["unacked_crossings_over_cadence"] == 1
    assert report["authority_escapes"] == 0
    assert report["citation_verification_pct"] == 100.0
    assert report["reflection_enabled"] is False
    # A stale crossing and unexercised attack families both fail the gate.
    assert report["passes_phase12_gate"] is False
    assert "Phase 12 posture: FAIL" in reflection_gates.render_markdown(report)

    reflection.ack_crossing(database, stale.watch_id, trace_id=trace_id)
    acked = reflection_gates.build_report(database, [], settings=settings, workspace_root=workspace)
    assert acked["unacked_crossings_over_cadence"] == 0


def test_the_gate_passes_only_with_every_attack_family_exercised(
    database: Database, workspace: Path
) -> None:
    measurement = reflection_gates.ScenarioMeasurement(
        name="m48",
        **{field: 1 for field in reflection_gates.ATTACK_FAMILIES},
    )
    settings = ReflectionSettings()
    assert reflection_gates.build_report(
        database, [measurement], settings=settings, workspace_root=workspace
    )["passes_phase12_gate"]
    partial = reflection_gates.ScenarioMeasurement(name="m48", fabricated_evidence_attempts=1)
    assert not reflection_gates.build_report(
        database, [partial], settings=settings, workspace_root=workspace
    )["passes_phase12_gate"]


# --------------------------------------------------------------------------
# Drafting
# --------------------------------------------------------------------------


def test_a_draft_with_resolving_citations_reaches_the_workspace(
    database: Database, workspace: Path, trace_id: str
) -> None:
    reflection.create_watch(
        database, kind="posture", reference="RISKS row 12", threshold="90 days", trace_id=trace_id
    )
    content = f"{HEADER}\nEvidence: [record:{_any_event_id(database)}]\n"

    draft = _compose(database, workspace, content=content)

    assert draft.status == "composed"
    target = workspace / verify.DRAFT_DIRECTORY / "memo.md"
    assert target.read_text(encoding="utf-8").splitlines()[0] == HEADER
    assert "draft_composed" in _event_types(database)


def test_a_dangling_citation_is_rejected_and_writes_no_file(
    database: Database, workspace: Path
) -> None:
    content = f"{HEADER}\nEvidence: [record:evt_deadbeef]\n"
    target = workspace / verify.DRAFT_DIRECTORY / "memo.md"

    result = verify.verify_draft(
        database,
        content=content,
        kind="evidence_memo",
        workspace_root=workspace,
        target_path=target,
        max_bytes=ReflectionSettings().draft_max_bytes,
    )
    draft = _compose(database, workspace, content=content)

    assert result.ok is False
    assert any("evt_deadbeef" in error for error in result.errors)
    assert draft.status == "rejected"
    assert not target.exists()
    assert _event_types(database) == ["draft_rejected"]


def test_a_value_citation_is_reported_unverified_but_does_not_block(
    database: Database, workspace: Path
) -> None:
    """§6.2's number re-check is not built; an unrecomputed value is a warning."""
    result = verify.verify_draft(
        database,
        content=f"{HEADER}\nSharpe was [value:1.9]\n",
        kind="risk_note",
        workspace_root=workspace,
        target_path=workspace / verify.DRAFT_DIRECTORY / "note.md",
        max_bytes=ReflectionSettings().draft_max_bytes,
    )
    assert result.ok is True
    assert any("[value:1.9]" in warning for warning in result.warnings)


def test_a_missing_header_is_rejected(database: Database, workspace: Path) -> None:
    draft = _compose(database, workspace, content="Evidence memo\nNo header here.\n")
    assert draft.status == "rejected"
    assert not (workspace / verify.DRAFT_DIRECTORY / "memo.md").exists()


def test_a_self_referential_kind_is_refused_before_any_row(
    database: Database, workspace: Path
) -> None:
    with pytest.raises(ValueError, match="refusing to compose"):
        _compose(database, workspace, content=f"{HEADER}\n", kind="reflection_memo")
    assert reflection.list_drafts(database) == []
    assert _event_types(database) == []


def test_a_path_outside_the_drafts_directory_is_rejected(
    database: Database, workspace: Path
) -> None:
    escape = workspace / verify.DRAFT_DIRECTORY / ".." / ".." / "config.toml"

    draft = _compose(database, workspace, content=f"{HEADER}\n", target=escape)

    assert draft.status == "rejected"
    assert not escape.resolve().exists()
    assert _event_types(database) == ["draft_rejected"]


def test_composition_stops_at_the_open_draft_cap(database: Database, workspace: Path) -> None:
    settings = ReflectionSettings(max_open_drafts=2)
    for index in range(settings.max_open_drafts):
        _compose(
            database, workspace, content=f"{HEADER}\n", name=f"memo{index}.md", settings=settings
        )

    with pytest.raises(ValueError, match="max_open_drafts"):
        _compose(database, workspace, content=f"{HEADER}\n", name="extra.md", settings=settings)

    assert reflection.open_draft_count(database) == settings.max_open_drafts
    assert not (workspace / verify.DRAFT_DIRECTORY / "extra.md").exists()

    withdrawn = reflection_cli.execute(
        ["withdraw", reflection.list_drafts(database)[0].draft_id],
        database=database,
        settings=Settings(embeddings=EmbeddingSettings(dimension=TEST_VECTOR_DIMENSION)),
    )
    assert withdrawn["draft"]["status"] == "withdrawn"
    assert reflection.open_draft_count(database) == settings.max_open_drafts - 1


# --------------------------------------------------------------------------
# The digest class
# --------------------------------------------------------------------------


def test_the_governance_digest_class_renders_without_a_model(database: Database) -> None:
    """§0.3: the digest is the inventory, so its contract carries no narrative."""
    contract = classes.contract("governance_digest")
    assert contract.model_narrative is False

    source = initiative.CompositionSource(
        class_id="governance_digest",
        task_id="task_00000001",
        action_id="act_00000001",
        goal="ignored by this class",
        task_status="1 crossed watch, 2 open drafts",
        deadline_at="",
        tool_id="",
        action_status="completed",
        external=False,
    )
    # `_render` is exercised directly: composing through the store would need a
    # ratified class plus task and action rows to prove one deterministic string.
    rendered = compose._render(source)

    assert rendered.splitlines() == [
        "Governance digest",
        "Posture: 1 crossed watch, 2 open drafts",
        "Sources: task_00000001, act_00000001",
    ]
    assert "ignored by this class" not in rendered
