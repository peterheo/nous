"""Process-level diagnostics: bounded, redacted error text and stderr logging.

The ``events`` table stays the durable audit record. This module exists for the
two cases it cannot serve: describing *why* something failed without ever
recording a raw value, and having any channel at all when the database itself is
the thing that is failing.

Every string that leaves here has passed through ``secrets.redact`` and a length
cap, so the "never log or store secret values" rule holds for log lines and
event payloads alike — the same discipline tool observations already use.
"""

from __future__ import annotations

import logging
import os
import sys

from harness.memory import secrets

MAX_DETAIL_CHARS = 256

_LOGGER_NAME = "nous"
_LEVELS = {
    "CRITICAL": logging.CRITICAL,
    "ERROR": logging.ERROR,
    "WARNING": logging.WARNING,
    "INFO": logging.INFO,
    "DEBUG": logging.DEBUG,
}
_configured = False


def safe_detail(text: str, *, limit: int = MAX_DETAIL_CHARS) -> str:
    """Redact then truncate arbitrary text so it is safe to record or log.

    Redaction runs before truncation: a cut credential is still a credential
    prefix, and the detector only recognises whole patterns.
    """
    redacted = secrets.redact(text).value
    if len(redacted) <= limit:
        return redacted
    return f"{redacted[:limit]}…"


def describe_error(error: BaseException) -> dict[str, str]:
    """Return the event/log fields for an exception: its type and safe message."""
    return {
        "error_type": type(error).__name__,
        "error_detail": safe_detail(str(error)),
    }


def get_logger(name: str = _LOGGER_NAME) -> logging.Logger:
    """Return the process logger, configuring stderr output on first use.

    Stderr only — journald and ``docker logs`` capture it. No files, no
    rotation, no config beyond ``NOUS_LOG_LEVEL`` (default WARNING).
    """
    global _configured
    root = logging.getLogger(_LOGGER_NAME)
    if not _configured:
        level = os.environ.get("NOUS_LOG_LEVEL", "WARNING").strip().upper()
        root.setLevel(_LEVELS.get(level, logging.WARNING))
        if not root.handlers:
            handler = logging.StreamHandler(sys.stderr)
            handler.setFormatter(
                logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
            )
            root.addHandler(handler)
        root.propagate = False
        _configured = True
    if name == _LOGGER_NAME:
        return root
    return root.getChild(name)
