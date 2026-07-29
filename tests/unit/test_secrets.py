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


def test_a_markdown_page_of_asset_urls_survives_instead_of_being_dropped_whole():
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
    """
    page = "Tomorrow: mostly sunny, high 85. " + " ".join(
        f"![i](https://cdn.example.com/assets/{token}/sprite.png)"
        for token in (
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
    )

    scrubbed, failed, _count, _patterns = _scrub(
        {"mcp_result": {"markdown": page}}, max_redactions=10
    )

    assert not failed, "a page of hashed asset URLs is not a secret dump"
    assert "mostly sunny, high 85" in scrubbed["mcp_result"]["markdown"]


def test_a_credential_in_a_wrapped_url_path_is_still_caught():
    """The other half: recognizing the URL must sharpen detection, not blunt it.

    Before, a credential-like path segment inside `![alt](…)` was caught only
    by accident, if the whole wrapper happened to score high enough. Now the
    path check applies to it directly.
    """
    wrapped = "[click](https://example.com/reset/Xq7vZ2pL9wR4kT6nJ8mB3cF5dH1gS0aY/confirm)"

    assert check(wrapped) is not None
    assert "Xq7vZ2pL9wR4kT6nJ8mB3cF5dH1gS0aY" not in redact(wrapped).value


def test_density_still_discards_an_output_that_is_genuinely_dense_with_secrets():
    """The cutoff must survive the change above, or it protects nothing."""
    dump = "\n".join(f"api_key_{index} = xQ7#vZ2!pL9@wR4$kT6%nJ8^mB3&cF5*" for index in range(12))

    _scrubbed, failed, _count, patterns = _scrub({"body": dump}, max_redactions=10)

    assert failed
    assert patterns
