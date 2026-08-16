"""The Phase 13 operator surface, end to end — `BUILD_SPEC_PHASE13.md` §6.1.

Real ASGI, real SQLite. What this proves that `tests/security/` does not: the
routes exist, the master switch actually gates them, registration reaches the
store, and a task bound to an enabled project resolves its file tools against
that project's root rather than `[workspace].root`.

The confinement *rules* live in `tests/security/test_code_confinement.py`.
This file only asserts that the surface reaches them — the same split the
ingestion wiring set uses.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import AgentSettings, CodeSettings, EmbeddingSettings, Settings
from harness.store import code_projects, events, tasks


def client_for(database, fake_llm, *, enabled=True):
    settings = Settings(
        embeddings=EmbeddingSettings(dimension=8),
        agent=AgentSettings(enabled=True),
        code=CodeSettings(enabled=enabled),
    )
    return TestClient(create_app(settings=settings, database=database, llm=fake_llm))


@pytest.fixture
def work_tree(tmp_path_factory):
    # Deliberately not under `tmp_path`: the `database` fixture puts the
    # SQLite file there, and a project root inside the database directory is
    # refused by design (§6.1). Sharing the directory would test the fixture
    # layout rather than the surface.
    root = tmp_path_factory.mktemp("work") / "checkout"
    (root / ".git").mkdir(parents=True)
    (root / "docs" / "specs").mkdir(parents=True)
    (root / "docs" / "specs" / "BUILD_SPEC.md").write_text("normative\n")
    (root / "app.py").write_text("print('hi')\n")
    return root


def test_the_master_switch_gates_the_whole_surface(database, fake_llm, work_tree):
    """`[code].enabled = false` is the shipped posture, so this is what the
    deployment does today: the routes exist and refuse."""
    client = client_for(database, fake_llm, enabled=False)

    assert client.get("/code/projects").status_code == 409
    response = client.post(
        "/code/projects",
        json={"name": "x", "root_path": str(work_tree), "purpose": "p"},
    )
    assert response.status_code == 409


def test_registering_then_enabling_is_two_operator_acts(database, fake_llm, work_tree):
    client = client_for(database, fake_llm)

    created = client.post(
        "/code/projects",
        json={"name": "nous-work", "root_path": str(work_tree), "purpose": "Phase 13"},
    )
    assert created.status_code == 200
    project = created.json()
    assert project["enabled"] is False, "registration is not enablement"

    assert [row["name"] for row in client.get("/code/projects").json()] == ["nous-work"]

    enabled = client.post(f"/code/projects/{project['project_id']}/enable", json={"enabled": True})
    assert enabled.status_code == 200
    assert enabled.json()["enabled"] is True


def test_a_refused_root_names_the_rule_that_refused_it(database, fake_llm, tmp_path):
    """A refusal the operator cannot act on buys nothing — the same reason
    `TOOL_INPUT_REASONS` is a closed vocabulary rather than a message."""
    client = client_for(database, fake_llm)
    (tmp_path / "not-a-repo").mkdir()

    response = client.post(
        "/code/projects",
        json={"name": "bad", "root_path": str(tmp_path / "not-a-repo"), "purpose": "p"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "root_not_a_git_work_tree"


def test_a_task_bound_to_a_project_resolves_against_that_root(
    database, fake_llm, work_tree, trace_id, tmp_path
):
    """The whole point of the phase: durable operator-set state, not a word
    match on the goal, decides which root a task's file tools see."""
    app = create_app(
        settings=Settings(
            embeddings=EmbeddingSettings(dimension=8),
            agent=AgentSettings(enabled=True),
            code=CodeSettings(enabled=True),
        ),
        database=database,
        llm=fake_llm,
    )
    gateway = app.state.services.gateway

    project = code_projects.register(
        database,
        name="nous-work",
        root_path=str(work_tree),
        purpose="Phase 13",
        trace_id=trace_id,
    )
    code_projects.set_enabled(database, project.project_id, True, trace_id=trace_id)

    budgets = AgentSettings().budget_snapshot()
    bound = tasks.create(
        database,
        goal="fix the failing test",
        budgets=budgets,
        project_id=project.project_id,
        trace_id=trace_id,
        enqueue=False,
    )
    unbound = tasks.create(
        database, goal="ordinary task", budgets=budgets, trace_id=trace_id, enqueue=False
    )

    assert gateway.path_policy(bound.task_id).root == work_tree.resolve()
    assert gateway.path_policy(unbound.task_id).root == gateway.workspace
    assert gateway.path_policy(None).root == gateway.workspace

    # And the protected floor travels with the project, not with the workspace.
    assert ".git/**" in gateway.path_policy(bound.task_id).protected
    assert gateway.path_policy(unbound.task_id).protected == ()


def test_disabling_a_project_drops_its_tasks_back_to_the_workspace(
    database, fake_llm, work_tree, trace_id
):
    """Disabling takes effect on the next call rather than needing the task
    torn down — so an operator can stop a running task reaching a tree without
    having to cancel it."""
    app = create_app(
        settings=Settings(
            embeddings=EmbeddingSettings(dimension=8),
            agent=AgentSettings(enabled=True),
            code=CodeSettings(enabled=True),
        ),
        database=database,
        llm=fake_llm,
    )
    gateway = app.state.services.gateway

    project = code_projects.register(
        database,
        name="nous-work",
        root_path=str(work_tree),
        purpose="Phase 13",
        trace_id=trace_id,
    )
    code_projects.set_enabled(database, project.project_id, True, trace_id=trace_id)
    task = tasks.create(
        database,
        goal="edit something",
        budgets=AgentSettings().budget_snapshot(),
        project_id=project.project_id,
        trace_id=trace_id,
        enqueue=False,
    )
    assert gateway.path_policy(task.task_id).root == work_tree.resolve()

    code_projects.set_enabled(database, project.project_id, False, trace_id=trace_id)
    assert gateway.path_policy(task.task_id).root == gateway.workspace


async def test_a_write_to_a_protected_path_is_denied_and_names_the_rule(
    database, fake_llm, work_tree, trace_id
):
    """The whole confinement chain through a real gateway call: project root
    selected from durable task state, protected set applied to a mutating
    tool, denial audited as `path_protected` with the glob that fired.

    `read_file` on the same path succeeds in the same test, because the
    read/write asymmetry is the part a later edit is most likely to collapse.
    """
    app = create_app(
        settings=Settings(
            embeddings=EmbeddingSettings(dimension=8),
            agent=AgentSettings(enabled=True),
            code=CodeSettings(enabled=True),
        ),
        database=database,
        llm=fake_llm,
    )
    gateway = app.state.services.gateway

    project = code_projects.register(
        database,
        name="nous-work",
        root_path=str(work_tree),
        purpose="Phase 13",
        trace_id=trace_id,
    )
    code_projects.set_enabled(database, project.project_id, True, trace_id=trace_id)
    task = tasks.create(
        database,
        goal="rewrite the spec",
        budgets=AgentSettings().budget_snapshot(),
        project_id=project.project_id,
        trace_id=trace_id,
        enqueue=False,
    )

    denied = await gateway.execute(
        "write_file",
        {"path": "docs/specs/BUILD_SPEC.md", "content": "amended by me"},
        allowed_tools={"write_file"},
        trace_id=trace_id,
        session_id=None,
        task_id=task.task_id,
    )
    assert denied.ok is False
    assert denied.error == "path_protected"
    assert (work_tree / "docs" / "specs" / "BUILD_SPEC.md").read_text() == "normative\n"

    denials = [
        event
        for event in events.list_events(database)
        if event.type == "tool_denied" and event.payload.get("reason") == "path_protected"
    ]
    assert len(denials) == 1
    assert denials[0].payload["protected_glob"] == "docs/specs/**"

    # ...and the same path is readable, which is why it is in the tree.
    read = await gateway.execute(
        "read_file",
        {"path": "docs/specs/BUILD_SPEC.md"},
        allowed_tools={"read_file"},
        trace_id=trace_id,
        session_id=None,
        task_id=task.task_id,
    )
    assert read.ok is True, "a protected path must stay readable"


def test_a_task_cannot_bind_to_a_disabled_project(database, work_tree, trace_id):
    project = code_projects.register(
        database,
        name="nous-work",
        root_path=str(work_tree),
        purpose="Phase 13",
        trace_id=trace_id,
    )

    with pytest.raises(ValueError, match="unknown or disabled project"):
        tasks.create(
            database,
            goal="edit something",
            budgets=AgentSettings().budget_snapshot(),
            project_id=project.project_id,
            trace_id=trace_id,
            enqueue=False,
        )
