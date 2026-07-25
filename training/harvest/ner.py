"""Local NER hardening that can only add to the deterministic abstraction floor."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from training.harvest.redact import HarvestOutcome, abstract_entities, process

LOGGER = logging.getLogger(__name__)
_LABELS = {
    "PERSON": "<NAME>",
    "LOCATION": "<PLACE>",
    "ORGANIZATION": "<ORG>",
    "EMAIL": "<EMAIL>",
    "DATE": "<DATE>",
    "PHONE": "<PHONE>",
    "IDENTIFIER": "<ID>",
}
NER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "entities": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "start": {"type": "integer"},
                    "end": {"type": "integer"},
                    "text": {"type": "string"},
                    "label": {"type": "string", "enum": sorted(_LABELS)},
                },
                "required": ["start", "end", "text", "label"],
            },
        }
    },
    "required": ["entities"],
}


@dataclass(frozen=True, slots=True)
class EntitySpan:
    start: int
    end: int
    text: str
    label: str


class NERProvider(Protocol):
    def entities(self, text: str) -> list[EntitySpan]: ...


class NERUnavailableError(RuntimeError):
    pass


class LocalNERClient:
    """Call a loopback OpenAI-compatible server with a strict span-only schema."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "local",
        timeout_s: float = 30,
    ) -> None:
        host = (urlsplit(base_url).hostname or "").casefold()
        if host not in {"127.0.0.1", "::1", "localhost"}:
            raise ValueError("NER endpoint must be loopback-local")
        self.base_url = base_url
        self.model = model
        self.timeout_s = timeout_s

    def entities(self, text: str) -> list[EntitySpan]:
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Identify identifying entities in the supplied text. Return exact "
                        "zero-based character spans only. Do not rewrite or repeat anything else."
                    ),
                },
                {"role": "user", "content": text},
            ],
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "harvest_ner", "schema": NER_SCHEMA, "strict": True},
            },
        }
        with httpx.Client(base_url=self.base_url, timeout=self.timeout_s) as client:
            response = client.post("/v1/chat/completions", json=payload)
            response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        value = json.loads(content)
        return [EntitySpan(**item) for item in value["entities"]]


def _validated_spans(
    text: str,
    spans: list[EntitySpan],
    *,
    strict: bool,
) -> list[EntitySpan]:
    valid: list[EntitySpan] = []
    occupied: list[tuple[int, int]] = []
    for span in sorted(spans, key=lambda item: (item.start, item.end)):
        if (
            span.label not in _LABELS
            or span.start < 0
            or span.end <= span.start
            or span.end > len(text)
            or text[span.start : span.end] != span.text
        ):
            if strict:
                raise ValueError("NER returned an invalid entity span")
            continue
        # The deterministic floor owns overlapping tokens and therefore its
        # established placeholder type can never be weakened by model output.
        _, floor_hits = abstract_entities(span.text)
        if floor_hits:
            continue
        if any(span.start < end and start < span.end for start, end in occupied):
            if strict:
                raise ValueError("NER returned overlapping entity spans")
            continue
        occupied.append((span.start, span.end))
        valid.append(span)
    return valid


def abstract_entities_hardened(
    text: str,
    provider: NERProvider,
    *,
    require_ner: bool = False,
) -> tuple[str, int]:
    """Apply model additions, then the deterministic floor."""
    try:
        spans = _validated_spans(text, provider.entities(text), strict=require_ner)
    except Exception as error:
        if require_ner:
            raise NERUnavailableError("required local NER is unavailable") from error
        floor, count = abstract_entities(text)
        LOGGER.warning("local NER unavailable; using deterministic floor: %s", error)
        return floor, count
    hardened = text
    for span in reversed(spans):
        hardened = hardened[: span.start] + _LABELS[span.label] + hardened[span.end :]
    hardened, floor_count = abstract_entities(hardened)
    return hardened, floor_count + len(spans)


def process_with_ner(
    content: str,
    provider: NERProvider,
    *,
    require_ner: bool = False,
) -> HarvestOutcome:
    """Run hard gates unchanged, then harden the kept output with local NER."""
    floor = process(content)
    if not floor.kept:
        return floor
    hardened, count = abstract_entities_hardened(
        content,
        provider,
        require_ner=require_ner,
    )
    return HarvestOutcome(True, "", hardened, count)
