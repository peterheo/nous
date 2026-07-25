"""Acceptance tests for the opt-in session reader.

Run from repo root: .venv/bin/python -m pytest training/harvest/tests -q
"""

from __future__ import annotations

import json

import pytest

from harness.ids import new_id
from harness.store import db, sessions
from training.harvest.consent import ConsentSet, load_consents, set_consent
from training.harvest.reader import (
    HarvestConsentRequiredError,
    read_opt_in_sessions,
    user_turns,
)


@pytest.fixture
def database(tmp_path):
    database = db.Database(tmp_path / "harness.db")
    db.initialize(database, vector_dimension=8)
    return database


def _session_with_turn(database, user_content, assistant_content="Noted."):
    session = sessions.create(database)
    sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content=user_content,
        assistant_content=assistant_content,
        trace_id=new_id("trace"),
    )
    return session.session_id


def test_reads_only_named_sessions(database):
    a = _session_with_turn(database, "I live in Denver.")
    _b = _session_with_turn(database, "I work at Acme.")  # not opted in
    turns = read_opt_in_sessions(database, [a], consents=ConsentSet(frozenset({a})))
    contents = [t.content for t in turns]
    assert "I live in Denver." in contents
    assert "I work at Acme." not in contents  # consent by construction


def test_user_turns_filters_assistant(database):
    a = _session_with_turn(database, "I live in Denver.", assistant_content="Got it.")
    only_user = user_turns(read_opt_in_sessions(database, [a], consents=ConsentSet(frozenset({a}))))
    assert [t.content for t in only_user] == ["I live in Denver."]
    assert all(t.role == "user" for t in only_user)


def test_missing_session_raises(database):
    with pytest.raises(sessions.SessionNotFound):
        read_opt_in_sessions(
            database,
            ["sess_does_not_exist"],
            consents=ConsentSet(frozenset({"sess_does_not_exist"})),
        )


def test_consent_is_durable_default_off_and_revocable(database, tmp_path):
    session_id = _session_with_turn(database, "I live in Denver.")
    ledger = tmp_path / "consents.jsonl"
    with pytest.raises(HarvestConsentRequiredError):
        read_opt_in_sessions(database, [session_id], consents=load_consents(ledger))

    assert set_consent(ledger, session_id=session_id, opted_in=True)
    turns = read_opt_in_sessions(database, [session_id], consents=load_consents(ledger))
    assert turns
    assert not set_consent(ledger, session_id=session_id, opted_in=True)

    assert set_consent(ledger, session_id=session_id, opted_in=False)
    with pytest.raises(HarvestConsentRequiredError):
        read_opt_in_sessions(database, [session_id], consents=load_consents(ledger))
    records = [json.loads(line) for line in ledger.read_text().splitlines()]
    assert len(records) == 2
    assert all(set(record) == {"session_id", "opted_in", "changed_at"} for record in records)
