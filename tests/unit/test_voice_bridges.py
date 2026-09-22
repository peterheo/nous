from __future__ import annotations

import os
import subprocess
import wave
from io import BytesIO
from unittest.mock import patch

from deploy.voice.kokoro_bridge import _pcm_wav
from deploy.voice.parakeet_bridge import _multipart_file, _transcribe


def test_multipart_file_preserves_audio_bytes() -> None:
    audio = b"RIFF\x00\xffbinary\r\naudio"
    boundary = "nous-boundary"
    body = (
        (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
            "Content-Type: audio/wav\r\n\r\n"
        ).encode()
        + audio
        + f"\r\n--{boundary}--\r\n".encode()
    )

    assert _multipart_file(f"multipart/form-data; boundary={boundary}", body) == audio


def test_transcribe_uses_anonymous_fd_and_fixed_arguments() -> None:
    completed = subprocess.CompletedProcess([], 0, stdout=" transcript\n", stderr="")
    with patch("deploy.voice.parakeet_bridge.subprocess.run", return_value=completed) as run:
        assert (
            _transcribe(b"audio", cli="/cli", model="/model", threads=6, timeout_s=60)
            == "transcript"
        )

    argv = run.call_args.args[0]
    assert argv[:7] == [
        "/cli",
        "--no-gpu",
        "--threads",
        "6",
        "--model",
        "/model",
        "--file",
    ]
    assert argv[7].startswith("/proc/self/fd/")
    assert run.call_args.kwargs["pass_fds"]
    assert not os.path.exists(argv[7])


def test_pcm_wav_returns_mono_pcm16() -> None:
    audio = _pcm_wav(b"\x00\x80\x00\x00\xff\x7f", 24_000)

    with wave.open(BytesIO(audio), "rb") as wav:
        assert wav.getnchannels() == 1
        assert wav.getsampwidth() == 2
        assert wav.getframerate() == 24_000
        assert wav.getnframes() == 3
