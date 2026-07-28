"""Root test configuration: collection policy and the shared fixture set.

Two policies here are load-bearing, both documented in ``tests/CLAUDE.md``:

* Anything under ``tests/live/`` is auto-marked ``live`` and deselected from
  every default run. Live endpoints are opt-in via ``-m live``.
* LangGraph pulls ``langsmith`` transitively, whose default destination is
  ``api.smith.langchain.com``. Both tracing switches are set at import time
  so a dependency default can never turn a test run into telemetry. Do not
  remove these, or ``-p no:langsmith`` in ``pyproject.toml``.
"""

from __future__ import annotations

import os
import shutil
from contextlib import closing
from pathlib import Path

import pytest

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"

from harness.config import AgentSettings, EmbeddingSettings, Settings  # noqa: E402
from harness.llm.fake import FakeLLM  # noqa: E402
from harness.store import db  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]

# Small enough to keep vector inserts cheap, large enough that the fake
# embedder's hash expansion still discriminates between texts.
TEST_VECTOR_DIMENSION = 8


# --------------------------------------------------------------------------
# Collection policy
# --------------------------------------------------------------------------


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Mark everything under ``tests/live/`` live, then deselect unless asked."""
    live_root = Path(__file__).parent / "live"
    for item in items:
        if live_root in Path(str(item.fspath)).parents:
            item.add_marker(pytest.mark.live)

    if config.option.markexpr.strip() == "live":
        return

    offline: list[pytest.Item] = []
    deselected: list[pytest.Item] = []
    for item in items:
        (offline if item.get_closest_marker("live") is None else deselected).append(item)
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = offline


# --------------------------------------------------------------------------
# Schema template
# --------------------------------------------------------------------------

# Modules that bound `initialize` at import time and so hold their own
# reference to it. Patching only `harness.store.db` would miss these.
_INITIALIZE_HOLDERS = ("harness.store.db", "harness.store", "harness.api.app")


def _checkpoint(path: Path) -> None:
    """Fold the WAL back into the main file so one file is the whole schema."""
    with closing(db.Database(path).connect()) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")


@pytest.fixture(scope="session", autouse=True)
def _schema_template(tmp_path_factory: pytest.TempPathFactory):
    """Build each empty schema once per session and copy it per test.

    Applying every numbered migration costs ~17 ms, and a suite of this size
    did it hundreds of times to produce byte-identical empty databases — 6.3 s
    of a 28 s run, when this was last measured.

    The migration runner is still exercised end to end: this falls through to
    the real function whenever a test has staged its own migration set or
    statement parser, or is re-initializing a database that already has
    content, which is exactly what ``tests/store/test_migrations.py`` and
    ``tests/recovery/`` do.
    """
    import importlib

    real_initialize = db.initialize
    real_migrations = db._MIGRATIONS
    real_statements = db._statements
    cache = tmp_path_factory.mktemp("schema-templates")
    templates: dict[int, Path] = {}

    def initialize(database: db.Database, *, vector_dimension: int = 768) -> None:
        staged = db._MIGRATIONS is not real_migrations or db._statements is not real_statements
        existing = database.path.exists() and database.path.stat().st_size > 0
        if staged or existing:
            return real_initialize(database, vector_dimension=vector_dimension)
        template = templates.get(vector_dimension)
        if template is None:
            template = cache / f"schema-{vector_dimension}.db"
            real_initialize(db.Database(template), vector_dimension=vector_dimension)
            _checkpoint(template)
            templates[vector_dimension] = template
        database.path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(template, database.path)
        return None

    holders = [importlib.import_module(name) for name in _INITIALIZE_HOLDERS]
    for module in holders:
        module.initialize = initialize
    try:
        yield
    finally:
        for module in holders:
            module.initialize = real_initialize


# --------------------------------------------------------------------------
# Shared fixtures
# --------------------------------------------------------------------------


@pytest.fixture
def database(tmp_path: Path) -> db.Database:
    """A real, empty SQLite database on disk.

    Persistence is never mocked. Every test that touches state runs against
    real SQLite with foreign keys on and WAL enabled.
    """
    value = db.Database(tmp_path / "harness.db")
    db.initialize(value, vector_dimension=TEST_VECTOR_DIMENSION)
    return value


@pytest.fixture
def settings() -> Settings:
    """Default settings at the small test embedding dimension.

    Deliberately not loaded from ``config.toml``: a test must not change
    behavior when an operator edits the deployment's configuration. Tests
    that care about a switch construct their own ``Settings``.
    """
    return Settings(embeddings=EmbeddingSettings(dimension=TEST_VECTOR_DIMENSION))


@pytest.fixture
def agent_settings() -> Settings:
    """Settings with the agent enabled, for task and agent-loop tests."""
    return Settings(
        embeddings=EmbeddingSettings(dimension=TEST_VECTOR_DIMENSION),
        agent=AgentSettings(enabled=True),
    )


@pytest.fixture
def fake_llm() -> FakeLLM:
    """The deterministic fake model. Never a real endpoint."""
    return FakeLLM(dimension=TEST_VECTOR_DIMENSION)


@pytest.fixture
def trace_id() -> str:
    """A fixed trace id, so event assertions can name it literally."""
    return "trace_00000001"
