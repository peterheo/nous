from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from harness.config import EmbeddingSettings, Settings
from harness.ids import new_id
from harness.store import db, sessions
from training.harvest import cli
from training.harvest.ner import EntitySpan
from training.harvest.preflight import verify_harvest_endpoint


class _NoopNER:
    def __init__(self, **_kwargs):
        pass

    def entities(self, _text: str) -> list[EntitySpan]:
        return []


def test_consent_command_then_build_queue_runs_with_strict_ner(
    monkeypatch,
    tmp_path,
):
    database_path = tmp_path / "harness.db"
    database = db.Database(database_path)
    db.initialize(database, vector_dimension=8)
    session = sessions.create(database)
    sessions.commit_turn(
        database,
        session_id=session.session_id,
        expected_version=session.version,
        user_content="I work with Maria Gomez.",
        assistant_content="Noted.",
        trace_id=new_id("trace"),
    )
    consents = tmp_path / "consents.jsonl"
    exclusions = tmp_path / "exclusions.jsonl"
    queue = tmp_path / "queue.jsonl"
    monkeypatch.setattr(
        cli,
        "load",
        lambda _path: Settings(embeddings=EmbeddingSettings(dimension=8)),
    )
    monkeypatch.setattr(cli, "LocalNERClient", _NoopNER)

    assert (
        cli.main(
            [
                "--consents",
                str(consents),
                "consent",
                "--database",
                str(database_path),
                "--session-id",
                session.session_id,
                "--grant",
            ]
        )
        == 0
    )
    assert (
        cli.main(
            [
                "--consents",
                str(consents),
                "--exclusions",
                str(exclusions),
                "build-queue",
                "--database",
                str(database_path),
                "--config",
                str(tmp_path / "ignored.toml"),
                "--output",
                str(queue),
                "--session-id",
                session.session_id,
            ]
        )
        == 0
    )
    records = [json.loads(line) for line in queue.read_text().splitlines()]
    assert {record["call_site"] for record in records} == {"control", "extraction"}


def test_preflight_requires_served_model_and_scale_zero(monkeypatch):
    responses = {
        "http://127.0.0.1:11235/health": {"status": "ok"},
        "http://127.0.0.1:11235/v1/models": {"data": [{"id": "Qwen3.6-27B-UD-Q4_K_XL.gguf"}]},
        "http://127.0.0.1:11235/lora-adapters": [],
    }
    monkeypatch.setattr(
        "training.harvest.preflight._get_json",
        lambda url: responses[url],
    )
    result = verify_harvest_endpoint(
        "http://127.0.0.1:11235",
        "Qwen3.6-27B-UD-Q4_K_XL.gguf",
    )
    assert result["scale_zero_confirmed"] is True

    responses["http://127.0.0.1:11235/lora-adapters"] = [{"path": "adapter.gguf", "scale": 1.0}]
    with pytest.raises(RuntimeError, match="active"):
        verify_harvest_endpoint(
            "http://127.0.0.1:11235",
            "Qwen3.6-27B-UD-Q4_K_XL.gguf",
        )


def test_live_harvest_wrapper_has_valid_shell_and_help():
    script = Path(__file__).parents[1] / "run_live_harvest.sh"
    syntax = subprocess.run(
        ["bash", "-n", script],
        check=False,
        capture_output=True,
        text=True,
    )
    assert syntax.returncode == 0, syntax.stderr
    help_result = subprocess.run(
        [script, "--help"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert help_result.returncode == 0
    assert "--database PATH --session-id ID" in help_result.stdout
