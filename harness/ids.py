"""Identifiers and timestamps shared by the harness."""

from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime

_PREFIX = re.compile(r"^[a-z][a-z0-9]*$")


def new_id(prefix: str) -> str:
    """Return an ID in the normative ``prefix_<8 hex chars>`` format."""
    if not _PREFIX.fullmatch(prefix):
        raise ValueError("ID prefixes must be lowercase alphanumeric strings")
    return f"{prefix}_{secrets.token_hex(4)}"


def utc_now() -> str:
    """Return the current UTC time as an ISO-8601 string."""
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")
