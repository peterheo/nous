"""Loopback HTTP bridge for Parakeet; request audio stays in anonymous memory."""

from __future__ import annotations

import json
import os
import subprocess
import threading
from email import policy
from email.parser import BytesParser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _multipart_file(content_type: str, body: bytes) -> bytes:
    if not content_type.lower().startswith("multipart/form-data"):
        raise ValueError("multipart/form-data required")
    envelope = (
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("ascii")
        + body
    )
    message = BytesParser(policy=policy.default).parsebytes(envelope)
    if not message.is_multipart():
        raise ValueError("invalid multipart body")
    for part in message.iter_parts():
        if part.get_param("name", header="content-disposition") == "file":
            audio = part.get_payload(decode=True)
            if isinstance(audio, bytes) and audio:
                return audio
    raise ValueError("file field required")


def _transcribe(
    audio: bytes, *, cli: str, model: str, threads: int, timeout_s: float
) -> str:
    fd = os.memfd_create("parakeet-audio", os.MFD_CLOEXEC)
    try:
        with os.fdopen(os.dup(fd), "wb") as stream:
            stream.write(audio)
        result = subprocess.run(
            [
                cli,
                "--no-gpu",
                "--threads",
                str(threads),
                "--model",
                model,
                "--file",
                f"/proc/self/fd/{fd}",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            pass_fds=(fd,),
        )
    finally:
        os.close(fd)
    if result.returncode != 0:
        raise RuntimeError("Parakeet inference failed")
    return result.stdout.strip()


class Handler(BaseHTTPRequestHandler):
    cli = os.environ.get(
        "PARAKEET_CLI",
        "/root/.voicemode/services/whisper/build-cpu/bin/parakeet-cli",
    )
    model = os.environ.get(
        "PARAKEET_MODEL", "/opt/nous-voice/models/parakeet-tdt-0.6b-v3-q8_0.bin"
    )
    threads = int(os.environ.get("PARAKEET_THREADS", "6"))
    timeout_s = float(os.environ.get("PARAKEET_TIMEOUT_S", "60"))
    max_audio_bytes = int(os.environ.get("PARAKEET_MAX_AUDIO_BYTES", "8000000"))
    transcription_lock = threading.Lock()

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/inference":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        if length <= 0:
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        if length > self.max_audio_bytes + 64_000:
            self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            return
        try:
            audio = _multipart_file(
                self.headers.get("Content-Type", ""), self.rfile.read(length)
            )
            if len(audio) > self.max_audio_bytes:
                self.send_error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
                return
            with self.transcription_lock:
                text = _transcribe(
                    audio,
                    cli=self.cli,
                    model=self.model,
                    threads=self.threads,
                    timeout_s=self.timeout_s,
                )
        except ValueError:
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            self.send_error(HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        response = json.dumps({"text": text}).encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> None:
    port = int(os.environ.get("PARAKEET_PORT", "8892"))
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
