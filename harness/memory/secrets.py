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


_URL_WRAPPER = "'\"[]{}(),<>`*"
_EMBEDDED_URL = re.compile(r"https?://")


def _embedded_url(token: str) -> tuple[int, str]:
    """Locate a URL inside a token that markup may have glued to it.

    Scraped pages arrive as markdown, so a URL almost never stands alone: it
    comes wrapped as ``![alt](https://…)``, ``<https://…>``, or in quotes. A
    leading ``![alt](`` survives `strip`, so the whole wrapper scored as one
    opaque token and every asset URL on a page read as a high-entropy secret —
    which is how scraping AccuWeather returned `secret_detected` twice on
    2026-07-29. Finding the scheme instead of demanding it at position zero
    makes the URL checks — path-segment credentials, query components — apply
    where before only the blunt entropy score did, so this detects *more*
    precisely rather than less.

    Returns ``(offset, url)``; offset is 0 and the token returned unchanged
    when it holds no URL.
    """
    match = _EMBEDDED_URL.search(token)
    if match is None:
        return 0, token
    start = match.start()
    return start, token[start:].rstrip(_URL_WRAPPER)


def _public_url(token: str) -> bool:
    """Does this token hold a public URL whose own parts we can judge?

    A query string used to disqualify it, which left every `?day=2` link on a
    scraped page scored as one opaque run by `_entropy`. That measure reads
    character *diversity*, so a hundred characters of prose glued to a URL
    clears 4.5 as a matter of course — 11 of the 25 fetch failures to
    2026-07-31 were ordinary pages discarded this way. Judging the query's own
    values instead is both looser on pages and stricter on credentials, the
    same trade `_embedded_url` made for paths.

    A fragment disqualified it for the same reason and cost the same way — a
    documentation page of `#section` anchors read as 22 credentials. Fragments
    are checked rather than trusted: an OAuth implicit flow really does return
    `#access_token=…`, and that is the same `k=v` shape a query carries.

    Userinfo still disqualifies: a URL carrying `user:password@` is a
    credential outright and must reach the blunt backstop.
    """
    _offset, normalized = _embedded_url(token.strip(_URL_WRAPPER))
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


# A high-entropy segment inside a public URL path. Still redacted everywhere a
# `high_entropy` hit is, but excluded from the redaction-density cutoff, since
# ordinary web pages carry dozens of hashed asset URLs and none of them make the
# page a secret.
URL_PATH_ENTROPY = "high_entropy_url_path"


def _public_url_has_high_entropy_path_segment(token: str) -> bool:
    _offset, normalized = _embedded_url(token.strip(_URL_WRAPPER))
    try:
        path = urlsplit(normalized).path
    except ValueError:
        return False
    return any(_segment_is_credential_like(segment) for segment in path.split("/"))


_QUERY_VALUE = re.compile(r"([^&=]*)=([^&]+)")
# Parameter names that make the value a credential whatever it scores. The
# entropy floor exists to keep slugs out of the path check, but a query value is
# not a slug: a meeting password is short by design, and `pwd=` naming it is
# better evidence than any measure of the value. A Zoom link's `pwd=` cost four
# real calendar events on 2026-07-31 by tripping the blunt score, and must keep
# tripping something now that the blunt score no longer sees it.
_CREDENTIAL_PARAMETERS = frozenset(
    {
        "auth",
        "key",
        "apikey",
        "api_key",
        "password",
        "pass",
        "pwd",
        "secret",
        "sig",
        "signature",
        "token",
        "access_token",
        "session",
        "sessionid",
        "session_id",
    }
)


_REDACTION_MARKER = "[REDACTED]"
# Matched without its brackets: those are `_URL_WRAPPER` characters, so a
# marker sitting at the end of a URL arrives here already trimmed to
# `[REDACTED`. Testing the bare word is what makes the check survive the trim.
_REDACTION_MARKER_CORE = _REDACTION_MARKER.strip(_URL_WRAPPER)


def _credential_query_value(name: str, value: str) -> bool:
    """A credential-named parameter is judged by its name, so it must stop
    matching once the value is gone — otherwise `redact` is not idempotent and
    `_scrub`'s re-scan backstop fails every output holding an `apikey=` link,
    however thoroughly it was just cleaned."""
    if _REDACTION_MARKER_CORE in value:
        return False
    return _named_credential(name) or _segment_is_credential_like(value)


def _named_credential(name: str) -> bool:
    return name.strip().lower() in _CREDENTIAL_PARAMETERS


def _keyed_components(normalized: str) -> list[tuple[str, int]]:
    """The URL's `k=v` components — query and fragment — with their offsets.

    Both are checked the same way. A query carries `pwd=`; a fragment carries
    an OAuth implicit-flow `#access_token=`. Neither is trusted, and neither
    disqualifies the URL from being judged by its parts.
    """
    try:
        parsed = urlsplit(normalized)
    except ValueError:
        return []
    components: list[tuple[str, int]] = []
    for component in (parsed.query, parsed.fragment):
        if not component:
            continue
        start = normalized.rfind(component)
        if start >= 0:
            components.append((component, start))
    return components


def _public_url_has_credential_query_value(token: str) -> bool:
    _offset, normalized = _embedded_url(token.strip(_URL_WRAPPER))
    return any(
        _credential_query_value(match.group(1), match.group(2))
        for component, _start in _keyed_components(normalized)
        for match in _QUERY_VALUE.finditer(component)
    )


def _url_query_redaction_spans(
    token: str, *, offset: int
) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Spans of credential-like query and fragment values, split by evidence.

    Returns ``(named, opaque)``. A parameter *named* as a credential — `pwd=`,
    `apikey=` — is evidence the output holds a secret, so it counts against the
    density cutoff. A value that is merely high-entropy under an ordinary name
    is a CDN signature or cache buster: redacted just the same, but no more
    evidence of a secret dump than the hashed asset paths beside it. Counting
    those cost the whole page — an Anthropic news article carried 16 of them.
    """
    leading = len(token) - len(token.lstrip(_URL_WRAPPER))
    embedded, normalized = _embedded_url(token.strip(_URL_WRAPPER))
    leading += embedded
    named: list[tuple[int, int]] = []
    opaque: list[tuple[int, int]] = []
    for component, component_start in _keyed_components(normalized):
        for match in _QUERY_VALUE.finditer(component):
            if not _credential_query_value(match.group(1), match.group(2)):
                continue
            start = offset + leading + component_start + match.start(2)
            span = (start, start + len(match.group(2)))
            (named if _named_credential(match.group(1)) else opaque).append(span)
    return named, opaque


def _url_path_redaction_spans(token: str, *, offset: int) -> list[tuple[int, int]]:
    stripped = _URL_WRAPPER
    leading = len(token) - len(token.lstrip(stripped))
    embedded, normalized = _embedded_url(token.strip(stripped))
    leading += embedded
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

    # Two entropy families, redacted identically and named apart. A hashed
    # segment inside a public URL path is overwhelmingly a CDN asset or cache
    # key, while a bare high-entropy token is the credential backstop. Both are
    # replaced — a credential really can sit in a path — but only the second is
    # evidence that an output is a secret dump, and callers weigh them
    # differently (`observation._scrub`).
    entropy_spans: list[tuple[int, int]] = []
    url_path_spans: list[tuple[int, int]] = []
    for match in _TOKEN.finditer(redacted):
        token = match.group()
        if _public_url(token):
            url_path_spans.extend(_url_path_redaction_spans(token, offset=match.start()))
            named, opaque = _url_query_redaction_spans(token, offset=match.start())
            entropy_spans.extend(named)
            url_path_spans.extend(opaque)
            # Markup can glue a token onto the front of a URL. The URL's own
            # parts are judged above; whatever preceded it still gets the blunt
            # score, so recognizing a URL never creates a place to hide one.
            prefix_end = match.start() + _embedded_url(token)[0]
            prefix = redacted[match.start() : prefix_end].strip(_URL_WRAPPER)
            if len(prefix) >= _HIGH_ENTROPY_PATH_MIN_CHARS and _entropy(prefix) > 4.5:
                entropy_spans.append((match.start(), prefix_end))
        elif _entropy(token) > 4.5:
            entropy_spans.append(match.span())
    for start, end in sorted(entropy_spans + url_path_spans, reverse=True):
        redacted = f"{redacted[:start]}[REDACTED]{redacted[end:]}"
    patterns.extend(["high_entropy"] * len(entropy_spans))
    patterns.extend([URL_PATH_ENTROPY] * len(url_path_spans))
    return Redaction(redacted, len(patterns), tuple(patterns))


def check(value: str) -> SecretMatch | None:
    """Return the first matched pattern name without retaining the secret value."""
    for name, pattern in _PATTERNS:
        if pattern.search(value):
            return SecretMatch(name)
    for token in _TOKEN.findall(value):
        if _public_url(token):
            if _public_url_has_high_entropy_path_segment(token):
                return SecretMatch("high_entropy")
            if _public_url_has_credential_query_value(token):
                return SecretMatch("high_entropy")
            prefix = token[: _embedded_url(token)[0]].strip(_URL_WRAPPER)
            if len(prefix) >= _HIGH_ENTROPY_PATH_MIN_CHARS and _entropy(prefix) > 4.5:
                return SecretMatch("high_entropy")
        elif _entropy(token) > 4.5:
            return SecretMatch("high_entropy")
    return None
