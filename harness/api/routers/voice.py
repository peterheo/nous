"""Voice I/O boundary — local engines, no durable audio or transcript."""

from __future__ import annotations

import io
import wave

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from harness.api.dependencies import feature_operator_dependency
from harness.api.models import VoiceSpeakRequest
from harness.api.services import Services
from harness.ids import new_id
from harness.speech_text import to_speech
from harness.store import events
from harness.store.db import transaction
from harness.voice import VoiceEngineError


def _record(services: Services, event_type: str, payload: dict[str, int | str]) -> None:
    with transaction(services.database) as connection:
        events.append(connection, trace_id=new_id("trace"), event_type=event_type, payload=payload)


def _duration_ms(audio: bytes) -> int:
    try:
        with wave.open(io.BytesIO(audio), "rb") as wav:
            if wav.getnchannels() != 1 or wav.getframerate() != 16_000:
                raise ValueError("WAV must be 16 kHz mono")
            return round(wav.getnframes() * 1000 / wav.getframerate())
    except (wave.Error, EOFError) as error:
        raise ValueError("body must be a valid WAV") from error


def _speakable(text: str, max_chars: int) -> str:
    """What the engine should be given, or the refusal the request earns.

    The cap is read against what the client sent, before normalization, so
    removing markers can never smuggle an oversize body past §5.4 — oversize
    input is rejected, never shortened.

    Markers themselves are formatting rather than words: an engine reads `**`
    aloud as "asterisk". Stripping them here rather than in a client keeps every
    caller — and every chunk of one reply — hearing the same text, and drops no
    word from it (`harness/speech_text.py`).
    """
    if len(text) > max_chars:
        raise HTTPException(status_code=413, detail="text exceeds character limit")
    spoken = to_speech(text)
    if not spoken:
        raise HTTPException(status_code=422, detail="text has nothing to speak")
    return spoken


def _engine_error(services: Services, error: VoiceEngineError) -> HTTPException:
    _record(services, "voice_engine_error", {"which": error.which, "status": error.status})
    return HTTPException(
        status_code=504 if error.status == "timeout" else 502, detail="voice engine unavailable"
    )


def build_router(services: Services) -> APIRouter:
    settings = services.settings.voice
    router = APIRouter(
        dependencies=[
            Depends(
                feature_operator_dependency(
                    lambda: settings.enabled, disabled_detail="voice is disabled"
                )
            )
        ]
    )

    @router.post("/voice/transcribe")
    async def transcribe(request: Request) -> dict[str, int | str]:
        if not request.headers.get("content-type", "").startswith("audio/wav"):
            raise HTTPException(status_code=415, detail="audio must be WAV")
        audio = await request.body()
        if len(audio) > settings.max_audio_bytes:
            raise HTTPException(status_code=413, detail="audio exceeds byte limit")
        try:
            duration_ms = _duration_ms(audio)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if duration_ms > settings.max_audio_seconds * 1000:
            raise HTTPException(status_code=413, detail="audio exceeds duration limit")
        try:
            text = await services.voice.transcribe(audio)
        except VoiceEngineError as error:
            raise _engine_error(services, error) from error
        _record(services, "voice_transcribed", {"duration_ms": duration_ms, "chars": len(text)})
        return {"text": text, "duration_ms": duration_ms}

    @router.post("/voice/speak")
    async def speak(body: VoiceSpeakRequest) -> Response:
        spoken = _speakable(body.text, settings.max_tts_chars)
        try:
            audio = await services.voice.speak(spoken)
        except VoiceEngineError as error:
            raise _engine_error(services, error) from error
        _record(services, "voice_synthesized", {"chars": len(spoken)})
        return Response(content=audio, media_type="audio/wav")

    return router
