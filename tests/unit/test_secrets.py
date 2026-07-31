"""The secret detector's regression corpus (invariant 8).

Both halves are required. A detector without a false-positive suite becomes
too noisy to keep on, and a detector that gets turned off protects nothing.

One representative per family on each side — not every spelling.
"""

from __future__ import annotations

import pytest

from harness.memory.secrets import check, redact
from harness.tools.observation import _scrub

TRUE_POSITIVES = [
    ("aws_access_key", "AKIAIOSFODNN7EXAMPLE"),
    ("aws_access_key", "aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"),
    ("private_key", "-----BEGIN RSA PRIVATE KEY-----\nMIIEow...\n-----END RSA PRIVATE KEY-----"),
    ("private_key", "-----BEGIN OPENSSH PRIVATE KEY-----"),
    ("jwt", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N"),
    ("bearer_token", "Authorization: Bearer sk-abc123def456ghi789"),
    ("password_assignment", "password = hunter2correcthorse"),
    ("webhook_url", "https://hooks.slack.com/services/T00000000/B00000000/XXXXXXXXXXXXXXXX"),
    ("webhook_url", "https://discord.com/api/webhooks/123456789012345678/aBcDeFgHiJkLmNoPqR"),
    # The backstop for credential shapes nobody wrote a regex for.
    ("high_entropy", "token: xQ7#vZ2!pL9@wR4$kT6%nJ8^mB3&cF5*"),
]

FALSE_POSITIVES = [
    ("uuid", "550e8400-e29b-41d4-a716-446655440000"),
    ("plain-url", "https://example.com/docs/getting-started"),
    ("url-with-anchor", "https://docs.python.org/3/library/sqlite3.html#module-sqlite3"),
    ("sha256-hash", "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
    ("calendar-id", "peterheo16@gmail.com"),
    ("google-event-id", "event id 6q9jd1p6c9j62b9k6cpj4b9k6cpm2b9o74o30c1g60o30c1g60"),
    ("json-document", '{"status": "ok", "count": 42, "items": ["a", "b"]}'),
    ("traceback-line", 'File "/root/nous/harness/store/tasks.py", line 1042, in dispatch_action'),
    ("prose", "The deployment finished successfully and the worker is healthy again."),
    ("dotted-identifier", "harness.store.memories.write_candidate"),
    ("docker-image", "ghcr.io/example/nous-harness:v0.1.0"),
    ("id-with-prefix", "task_a29ecb59 and action_3f2504e0 and mem_0badc0de"),
    ("file-path", "/root/nous/harness/store/migrations/0016_parallel_action_batches.sql"),
    ("readable-slug-url", "https://www.tripadvisor.com/Restaurants-g57722-zfp58-Portland.html"),
    ("dependency-list", "fastapi 0.115.6, httpx 0.28.1, pydantic 2.10.4, sqlite-vec 0.1.6"),
    ("password-as-prose", "I forgot my password again, can you help?"),
]


@pytest.mark.parametrize(("pattern", "value"), TRUE_POSITIVES)
def test_a_credential_is_detected_and_named_by_pattern(pattern, value):
    match = check(value)

    assert match is not None, "credential not detected"
    assert match.pattern == pattern


@pytest.mark.parametrize(("_pattern", "value"), TRUE_POSITIVES)
def test_a_detected_credential_is_removed_from_the_text(_pattern, value):
    result = redact(value)

    assert result.count >= 1
    assert "[REDACTED]" in result.value
    assert check(result.value) is None, "redacted output still trips the detector"


def test_the_match_names_the_pattern_and_never_carries_the_value():
    """Events record only the pattern name. If ``SecretMatch`` carried the
    secret, every audit row would become a credential store."""
    secret = "AKIAIOSFODNN7EXAMPLE"

    match = check(f"key: {secret}")

    assert match.pattern == "aws_access_key"
    assert secret not in repr(match)
    assert secret not in str(match)


@pytest.mark.parametrize(("label", "value"), FALSE_POSITIVES, ids=[x for x, _ in FALSE_POSITIVES])
def test_ordinary_technical_text_is_neither_flagged_nor_damaged(label, value):
    assert check(value) is None, f"{label} was misread as a credential"

    result = redact(value)
    assert result.value == value, f"{label} was damaged by redaction"
    assert result.count == 0


def test_several_secrets_in_one_string_are_all_removed_and_redaction_is_idempotent():
    value = "AKIAIOSFODNN7EXAMPLE and password = hunter2correcthorse and Bearer AbCdEf0123456789"

    once = redact(value)
    twice = redact(once.value)

    assert once.count >= 3
    assert check(once.value) is None
    assert set(once.patterns) >= {"aws_access_key", "password_assignment", "bearer_token"}
    assert twice.value == once.value
    assert twice.count == 0


def test_a_hex_token_in_a_url_path_is_a_recorded_blind_spot():
    """Hex's 16-character alphabet caps folded entropy at exactly 4.0 and the
    path heuristic uses a strict 4.0 floor, so a hex path segment does not
    trip it. Asserted so the gap cannot move unnoticed; the gateway's
    per-result redaction is what guards it in practice."""
    assert check("https://example.com/reset/0123456789abcdef0123456789abcdef") is None


@pytest.mark.parametrize("value", ["", "   ", "\n\n"])
def test_empty_input_is_handled(value):
    assert check(value) is None
    assert redact(value).value == value


_HASHED_ASSETS = (
    "a3f9c1e2b7d4",
    "9f2e8a1c4b6d",
    "7c5d3e9f1a2b",
    "b8e4f6a2c9d1",
    "1d7b3f5e8a4c",
    "e2a6c8b4d1f7",
    "4f9d2e7a5c3b",
    "c1b5a9e3f7d2",
    "6a3e1c8b5d9f",
    "2b7f4a6c1e8d",
    "8d4c2f9b6a3e",
    "5e1a7d3c9b4f",
)

ORDINARY_PAGES = [
    # Queryless asset URLs — the 2026-07-29 case.
    (
        "hashed-asset-urls",
        " ".join(
            f"![i](https://cdn.example.com/assets/{token}/sprite.png)" for token in _HASHED_ASSETS
        ),
    ),
    # The same markup with a query string on each link, which is what every
    # link on a real forecast page looks like — the 2026-07-31 case.
    (
        "links-with-query-strings",
        " ".join(
            f"[{index}%](https://www.example.com/en/us/falls-church/weather-forecast/336255?day={index}&partner=web)"
            for index in range(1, 13)
        ),
    ),
    # A fragment disqualified the URL exactly as a query did, so a page of
    # section anchors — a documentation page — failed the same way.
    (
        "anchor-links",
        " ".join(
            f"[Section {index}](https://sqlite.example.org/wal.html#checkpoint_starvation_{index})"
            for index in range(1, 13)
        ),
    ),
    # Opaque query values under ordinary names: CDN signatures and cache
    # busters. Redacted like any hashed path segment, but they are not evidence
    # the page is a secret dump — counting them cost a whole article.
    (
        "cdn-signature-query-values",
        " ".join(
            f"![i](https://images.example.com/photo-{index}?auto=format&w=1200&s={token}{token})"
            for index, token in enumerate(_HASHED_ASSETS)
        ),
    ),
]


@pytest.mark.parametrize(("label", "links"), ORDINARY_PAGES, ids=[x for x, _ in ORDINARY_PAGES])
def test_a_markdown_page_of_ordinary_links_survives_instead_of_being_dropped_whole(label, links):
    """A URL glued to markup is still a URL, and must be judged as one.

    `_TOKEN` grabs whitespace-delimited runs, so a scraped `![alt](https://…)`
    arrives with its wrapper attached. `strip` removed quotes and brackets but
    not a leading `![alt](`, so the URL checks never applied and the whole
    wrapper fell through to the blunt entropy score — every asset URL on a page
    reading as a credential. Past ten of them the density cutoff discarded the
    entire observation: scraping AccuWeather returned `secret_detected` in
    task_5c3dc0b5 and again in task_8d60dc18 (2026-07-29), and losing the page
    the second time is why the agent answered from stale snippets and got the
    forecast wrong.

    The 2026-07-29 repair recognized only *queryless* URLs, so every link
    carrying `?day=2` stayed on the blunt-entropy path and the same page kept
    failing — 11 of the 25 fetch failures to 2026-07-31, and the single largest
    cause of them. Shannon entropy over a 100-character run of prose plus a URL
    measures character diversity, not secrecy: such a token is above 4.5 as a
    matter of course, so this was never a near miss.
    """
    page = f"Tomorrow: mostly sunny, high 85. {links}"

    scrubbed, failed, _count, _patterns = _scrub(
        {"mcp_result": {"markdown": page}}, max_redactions=10
    )

    assert not failed, f"a page of {label} is not a secret dump"
    assert "mostly sunny, high 85" in scrubbed["mcp_result"]["markdown"]


_LONG_SECRET = "Xq7vZ2pL9wR4kT6nJ8mB3cF5dH1gS0aY"

CREDENTIALS_IN_URLS = [
    (
        "in-a-path-segment",
        f"[click](https://example.com/reset/{_LONG_SECRET}/confirm)",
        _LONG_SECRET,
    ),
    # A meeting password is the case that cost four real calendar events on
    # 2026-07-31, so widening the URL branch must not stop catching it.
    (
        "in-a-query-value",
        f"[join](https://example.zoom.us/j/98765432101?pwd={_LONG_SECRET})",
        _LONG_SECRET,
    ),
    # And a short one, which no entropy measure can distinguish from a slug.
    # The parameter name is the evidence here; before this the blunt score on
    # the glued token was doing the work, and it no longer sees the token.
    (
        "in-a-short-query-value",
        "[join](https://example.zoom.us/j/98765432101?pwd=aB3dE7gH)",
        "aB3dE7gH",
    ),
    # Glued in front of the URL, as a markdown link label. Recognizing a URL
    # inside a token means the rest of that token stops being scored, so the
    # prefix must be scored on its own — otherwise widening the URL branch
    # would have built a place to hide a credential in plain sight.
    (
        "as-the-link-label-before-a-url",
        f"[{_LONG_SECRET}](https://example.com/page)",
        _LONG_SECRET,
    ),
]


@pytest.mark.parametrize(
    ("label", "wrapped", "secret"), CREDENTIALS_IN_URLS, ids=[x for x, _, _ in CREDENTIALS_IN_URLS]
)
def test_a_credential_inside_a_wrapped_url_is_still_caught(label, wrapped, secret):
    """The other half: recognizing the URL must sharpen detection, not blunt it.

    Before, a credential-like segment inside `![alt](…)` was caught only by
    accident, if the whole wrapper happened to score high enough. Now the URL's
    own parts are checked directly — path segments, and query values by both
    name and shape.
    """
    assert check(wrapped) is not None, f"a credential {label} must be detected"
    cleaned = redact(wrapped).value
    assert secret not in cleaned
    # Idempotence is load-bearing, not hygiene: `_scrub` re-scans after
    # redacting and fails the whole observation on anything still matching. A
    # rule that judges a query value by its parameter name goes on matching
    # after the value is gone unless it is told not to, which discarded a real
    # page that held nothing but an `apikey=` template placeholder.
    assert check(cleaned) is None, f"redacting a credential {label} must settle"


SECRET_DUMPS = [
    (
        "bare-assignments",
        "\n".join(f"api_key_{i} = xQ7#vZ2!pL9@wR4$kT6%nJ8^mB3&cF5*" for i in range(12)),
    ),
    # Credential-*named* query parameters are the half of the URL rule that
    # must still count toward density, or widening the URL branch would have
    # turned a page of live api keys into an ordinary page.
    (
        "credential-named-query-parameters",
        "\n".join(
            f"[link](https://api.example.com/v1/resource/{i}?apikey=Xq7vZ2pL9wR4kT6nJ8mB3cF5dH1gS0aY)"
            for i in range(12)
        ),
    ),
]


@pytest.mark.parametrize(("label", "dump"), SECRET_DUMPS, ids=[x for x, _ in SECRET_DUMPS])
def test_density_still_discards_an_output_that_is_genuinely_dense_with_secrets(label, dump):
    """The cutoff must survive the changes above, or it protects nothing."""
    _scrubbed, failed, _count, patterns = _scrub({"body": dump}, max_redactions=10)

    assert failed, f"{label} must still be discarded as a secret dump"
    assert patterns
