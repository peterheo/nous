"""Shared fixtures for the codebase-health maintenance suites."""

from __future__ import annotations

import pytest

from harness.store import db


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database
