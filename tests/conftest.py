"""Global test collection policy: live endpoints are explicit opt-in."""

from __future__ import annotations

import os
import shutil
from contextlib import closing
from pathlib import Path

import pytest

from harness.store import db

# LangGraph brings langsmith transitively. Keep both tracing switches explicit
# during collection so a dependency default can never turn tests into telemetry.
os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    run_live = config.option.markexpr.strip() == "live"
    if run_live:
        return
    offline: list[pytest.Item] = []
    deselected: list[pytest.Item] = []
    for item in items:
        if item.get_closest_marker("live") is None:
            offline.append(item)
        else:
            deselected.append(item)
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = offline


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

    Applying every numbered migration costs ~17 ms and the suite did it 355
    times (6.3 s of a 28 s run) to produce byte-identical empty databases. The
    migration runner itself is still exercised: this falls through to the real
    function whenever a test has staged its own migration set or statement
    parser, or is re-initializing a database that already has content — which
    is exactly what the migration, rollback, and idempotence tests do.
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
