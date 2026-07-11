"""Deterministic credential and high-entropy token detection."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SecretMatch:
    pattern: str


_PATTERNS = (
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    (
        "aws_access_key",
        re.compile(r"\baws_(?:secret_)?access_key(?:_id)?\s*=\s*\S+", re.IGNORECASE),
    ),
    (
        "private_key",
        re.compile(
            r"-----BEGIN (?:(?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY|"
            r"PGP PRIVATE KEY BLOCK)-----",
            re.IGNORECASE,
        ),
    ),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
    ),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE)),
    ("password_assignment", re.compile(r"\bpassword\s*=\s*\S+", re.IGNORECASE)),
)
_TOKEN = re.compile(r"\S{20,}")


def _entropy(token: str) -> float:
    counts = Counter(token)
    length = len(token)
    return -sum((count / length) * math.log2(count / length) for count in counts.values())


def check(value: str) -> SecretMatch | None:
    """Return the first matched pattern name without retaining the secret value."""
    for name, pattern in _PATTERNS:
        if pattern.search(value):
            return SecretMatch(name)
    for token in _TOKEN.findall(value):
        if _entropy(token) > 4.5:
            return SecretMatch("high_entropy")
    return None
