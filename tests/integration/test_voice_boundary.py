"""The TTS boundary, wired (invariant 15) — `BUILD_SPEC_MOBILE.md` §5.4.

`harness/speech_text.py` is proven in `unit/`. What is proven here is that the
route actually uses it: that the bytes leaving for the engine carry no
formatting markers, and that the cap still reads the body the client sent.
"""

from __future__ import annotations

import io
import json
import wave

import httpx
import pytest
from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.config import EmbeddingSettings, Settings, VoiceSettings
from harness.store import events

MARKED_UP = "### Done\n\n- The **judge** is back, on `vLLM`.\n"


def _wav() -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16_000)
        handle.writeframes(b"\x00\x00" * 16_000)
    return output.getvalue()


@pytest.fixture
def engine_texts() -> list[str]:
    return []


@pytest.fixture
def client(database, fake_llm, engine_texts: list[str]) -> TestClient:
    def handler(request: httpx.Request) -> httpx.Response:
        engine_texts.append(json.loads(request.content)["text"])
        return httpx.Response(200, content=_wav(), headers={"content-type": "audio/wav"})

    return TestClient(
        create_app(
            settings=Settings(
                embeddings=EmbeddingSettings(dimension=8),
                voice=VoiceSettings(enabled=True, max_tts_chars=64),
            ),
            database=database,
            llm=fake_llm,
            voice_transport=httpx.MockTransport(handler),
        )
    )


def _synthesized_chars(database) -> list[int]:
    recorded = events.list_by_types(database, ("voice_synthesized",))
    return [event.payload["chars"] for event in recorded]


def test_the_engine_is_asked_to_speak_what_a_reader_sees(client, database, engine_texts) -> None:
    response = client.post("/voice/speak", json={"text": MARKED_UP})

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert engine_texts == ["Done\n\nThe judge is back, on vLLM."]
    # The metadata event counts what was spoken, which is what the engine was
    # given — §9 keeps this to `{chars}` and nothing else.
    assert _synthesized_chars(database) == [len(engine_texts[0])]


def test_text_that_is_only_markers_reaches_no_engine(client, engine_texts) -> None:
    response = client.post("/voice/speak", json={"text": "***"})

    assert response.status_code == 422
    assert engine_texts == []


def test_the_cap_is_read_against_the_body_the_client_sent(client, engine_texts) -> None:
    # Oversize input is rejected, never truncated (§5.4). Normalization shrinks
    # text, so checking the cap afterwards would quietly admit a body over it.
    oversize = "**" + "word " * 20 + "**"
    assert len(oversize) > 64

    response = client.post("/voice/speak", json={"text": oversize})

    assert response.status_code == 413
    assert engine_texts == []
