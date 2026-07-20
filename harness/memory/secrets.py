"""Deterministic credential and high-entropy token detection."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True, slots=True)
class SecretMatch:
    pattern: str


@dataclass(frozen=True, slots=True)
class Redaction:
    value: str
    count: int
    patterns: tuple[str, ...]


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
    (
        "webhook_url",
        re.compile(
            r"https?://hooks\.slack\.com/services/[^\s/?#]+/[^\s/?#]+/[^\s/?#]+",
            re.IGNORECASE,
        ),
    ),
    (
        "webhook_url",
        re.compile(
            r"https?://(?:(?:canary|ptb)\.)?discord(?:app)?\.com/"
            r"api(?:/v\d+)?/webhooks/\d+/[^\s/?#]+",
            re.IGNORECASE,
        ),
    ),
)
_TOKEN = re.compile(r"\S{20,}")
_HIGH_ENTROPY_PATH_MIN_CHARS = 20
# Path-segment credential heuristic works on the case-folded, separator-free
# segment: separators and letter case are what carry human word structure, so
# folding collapses slugs toward natural-language entropy while random tokens
# stay dense. Hex's 16-char alphabet caps folded entropy at exactly 4.0, so the
# strict 4.0 floor preserves the recorded hex-in-path blind spot by construction.
_PATH_SEPARATORS = re.compile(r"[-_.+()~,]")
_DIGIT_LETTER_EDGE = re.compile(r"\d[a-z]|[a-z]\d")
_FOLDED_STRONG_THRESHOLD = 4.45
_FOLDED_WEAK_THRESHOLD = 4.0
# Five edges keeps multi-geo-code slugs (Restaurants-g57722-zfp58-…, ≤4 edges)
# out while still catching digit-interleaved token shapes (≥5). Short base64url
# tokens with clustered digits sit inside the slug envelope and are an accepted
# blind spot alongside hex; the gateway's per-result redaction guards that gap.
_MIN_DIGIT_LETTER_EDGES = 5


def _entropy(token: str) -> float:
    counts = Counter(token)
    length = len(token)
    return -sum((count / length) * math.log2(count / length) for count in counts.values())


def _queryless_public_url(token: str) -> bool:
    normalized = token.strip("'\"[]{}(),")
    try:
        parsed = urlsplit(normalized)
        hostname = parsed.hostname
    except ValueError:
        return False
    return (
        parsed.scheme in {"http", "https"}
        and bool(hostname)
        and parsed.username is None
        and parsed.password is None
        and not parsed.query
        and not parsed.fragment
    )


def _segment_is_credential_like(segment: str) -> bool:
    if len(segment) < _HIGH_ENTROPY_PATH_MIN_CHARS:
        return False
    folded = _PATH_SEPARATORS.sub("", segment.lower())
    if not folded:
        return False
    entropy = _entropy(folded)
    if entropy > _FOLDED_STRONG_THRESHOLD:
        return True
    return (
        entropy > _FOLDED_WEAK_THRESHOLD
        and len(_DIGIT_LETTER_EDGE.findall(folded)) >= _MIN_DIGIT_LETTER_EDGES
    )


def _public_url_has_high_entropy_path_segment(token: str) -> bool:
    normalized = token.strip("'\"[]{}(),")
    try:
        path = urlsplit(normalized).path
    except ValueError:
        return False
    return any(_segment_is_credential_like(segment) for segment in path.split("/"))


def _url_path_redaction_spans(token: str, *, offset: int) -> list[tuple[int, int]]:
    stripped = "'\"[]{}(),"
    normalized = token.strip(stripped)
    leading = len(token) - len(token.lstrip(stripped))
    try:
        path = urlsplit(normalized).path
    except ValueError:
        return []
    path_start = normalized.find(path)
    if path_start < 0:
        return []
    spans: list[tuple[int, int]] = []
    for match in re.finditer(r"[^/]+", path):
        if _segment_is_credential_like(match.group()):
            start = offset + leading + path_start + match.start()
            spans.append((start, start + len(match.group())))
    return spans


def redact(value: str) -> Redaction:
    """Replace detector-matched spans without changing ``check`` semantics."""
    redacted = value
    patterns: list[str] = []
    for name, pattern in _PATTERNS:
        redacted, count = pattern.subn("[REDACTED]", redacted)
        patterns.extend([name] * count)

    entropy_spans: list[tuple[int, int]] = []
    for match in _TOKEN.finditer(redacted):
        token = match.group()
        if _queryless_public_url(token):
            entropy_spans.extend(_url_path_redaction_spans(token, offset=match.start()))
        elif _entropy(token) > 4.5:
            entropy_spans.append(match.span())
    for start, end in reversed(entropy_spans):
        redacted = f"{redacted[:start]}[REDACTED]{redacted[end:]}"
    patterns.extend(["high_entropy"] * len(entropy_spans))
    return Redaction(redacted, len(patterns), tuple(patterns))


def check(value: str) -> SecretMatch | None:
    """Return the first matched pattern name without retaining the secret value."""
    for name, pattern in _PATTERNS:
        if pattern.search(value):
            return SecretMatch(name)
    for token in _TOKEN.findall(value):
        if _queryless_public_url(token):
            if _public_url_has_high_entropy_path_segment(token):
                return SecretMatch("high_entropy")
        elif _entropy(token) > 4.5:
            return SecretMatch("high_entropy")
    return None
