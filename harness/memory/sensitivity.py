"""Deterministic topic guards for sensitive personal memory."""

from __future__ import annotations

import re

_SENSITIVE_TOPIC = re.compile(
    r"\b(?:therapy|therapist|counsel(?:ing|lor)?|mental[ -]?health|psychiatr\w*|"
    r"psycholog\w*|doctor|physician|diagnos\w*|medicat\w*|prescription|"
    r"bank|salary|income|debt|sexual|intimate|password|credential|auth(?:entication)?)\b|"
    r"\bdr\.",
    re.IGNORECASE,
)


def contains_sensitive_topic(*values: str) -> bool:
    """Return whether any value explicitly names a sensitive topic."""
    return any(_SENSITIVE_TOPIC.search(value) is not None for value in values)
