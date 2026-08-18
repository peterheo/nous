"""Loopback HTTP bridge for Kokoro; synthesized audio never touches disk."""

from __future__ import annotations

import io
import json
import os
import threading
import wave
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


def _pcm_wav(pcm: bytes, sample_rate: int) -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm)
    return output.getvalue()


def _wav_bytes(samples: Any, sample_rate: int) -> bytes:
    import numpy as np

    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    return _pcm_wav(pcm, sample_rate)


class Handler(BaseHTTPRequestHandler):
    engine: Any = None
    voice = os.environ.get("KOKORO_VOICE", "am_michael")
    language = os.environ.get("KOKORO_LANGUAGE", "en-us")
    speed = float(os.environ.get("KOKORO_SPEED", "1.0"))
    max_chars = int(os.environ.get("KOKORO_MAX_CHARS", "4000"))
    synthesis_lock = threading.Lock()

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/synthesize":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > self.max_chars * 4 + 1024:
                raise ValueError
            payload = json.loads(self.rfile.read(length))
            text = payload["text"]
            if not isinstance(text, str) or not text or len(text) > self.max_chars:
                raise ValueError
            with self.synthesis_lock:
                samples, sample_rate = self.engine.create(
                    text,
                    voice=self.voice,
                    speed=self.speed,
                    lang=self.language,
                )
            audio = _wav_bytes(samples, sample_rate)
        except (AssertionError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        except Exception:
            self.send_error(HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(audio)))
        self.end_headers()
        self.wfile.write(audio)

    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> None:
    from kokoro_onnx import Kokoro

    Handler.engine = Kokoro(
        os.environ["KOKORO_MODEL"], os.environ["KOKORO_VOICES"]
    )
    port = int(os.environ.get("KOKORO_PORT", "8893"))
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
