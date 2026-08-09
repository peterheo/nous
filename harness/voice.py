"""Local-only HTTP clients for the speech engines."""

from __future__ import annotations

from typing import Any

import httpx

from harness.config import VoiceSettings


class VoiceEngineError(RuntimeError):
    def __init__(self, which: str, status: str) -> None:
        super().__init__(f"{which} engine {status}")
        self.which = which
        self.status = status


class VoiceClient:
    def __init__(
        self, settings: VoiceSettings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._clients: dict[str, httpx.AsyncClient] = {}

    def _client_for(self, base_url: str) -> httpx.AsyncClient:
        client = self._clients.get(base_url)
        if client is None:
            client = httpx.AsyncClient(base_url=base_url, transport=self._transport)
            self._clients[base_url] = client
        return client

    async def aclose(self) -> None:
        clients, self._clients = list(self._clients.values()), {}
        for client in clients:
            await client.aclose()

    async def transcribe(self, audio: bytes) -> str:
        response = await self._post(
            "stt",
            self._settings.stt_base_url,
            "/inference",
            files={"file": ("audio.wav", audio, "audio/wav")},
        )
        try:
            text = response.json()["text"]
        except (ValueError, KeyError, TypeError) as error:
            raise VoiceEngineError("stt", "invalid_response") from error
        if not isinstance(text, str):
            raise VoiceEngineError("stt", "invalid_response")
        return text

    async def speak(self, text: str) -> bytes:
        response = await self._post(
            "tts", self._settings.tts_base_url, "/synthesize", json={"text": text}
        )
        if not response.headers.get("content-type", "").startswith("audio/wav"):
            raise VoiceEngineError("tts", "invalid_response")
        return response.content

    async def _post(self, which: str, base_url: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._client_for(base_url).post(
                path, timeout=self._settings.timeout_s, **kwargs
            )
        except httpx.TimeoutException as error:
            raise VoiceEngineError(which, "timeout") from error
        except httpx.TransportError as error:
            raise VoiceEngineError(which, "unavailable") from error
        if response.is_error:
            raise VoiceEngineError(which, f"http_{response.status_code}")
        return response
