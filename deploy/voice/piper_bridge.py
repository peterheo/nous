"""Minimal local HTTP bridge for Piper; audio never touches disk."""

from __future__ import annotations

import io
import json
import os
import wave
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from piper import PiperVoice

VOICE = PiperVoice.load(os.environ["PIPER_VOICE_MODEL"])


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/synthesize":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length))
            text = payload["text"]
            if not isinstance(text, str):
                raise ValueError
            output = io.BytesIO()
            with wave.open(output, "wb") as wav:
                VOICE.synthesize_wav(text, wav)
        except (KeyError, ValueError, json.JSONDecodeError):
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        audio = output.getvalue()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(audio)))
        self.end_headers()
        self.wfile.write(audio)

    def log_message(self, format: str, *args: object) -> None:
        return


ThreadingHTTPServer(("127.0.0.1", 8893), Handler).serve_forever()
