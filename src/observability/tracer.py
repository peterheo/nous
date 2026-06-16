"""Structured tracing with trace_id propagation and per-stage timing."""

import json
import logging
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

from src.config import get_config

_trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)
_session_id_var: ContextVar[str | None] = ContextVar("session_id", default=None)
_tier_var: ContextVar[str | None] = ContextVar("tier", default=None)


@dataclass
class Span:
    trace_id: str
    session_id: str | None
    stage: str
    tier: str | None
    latency_ms: float
    metadata: dict[str, Any] = field(default_factory=dict)


class Tracer:
    """Structured JSON logger with trace_id propagation."""

    def __init__(self):
        config = get_config().section("observability")
        log_dir = Path(config.get("log_dir", "./logs"))
        log_dir.mkdir(parents=True, exist_ok=True)

        self.logger = logging.getLogger("cogagent")
        self.logger.setLevel(getattr(logging, config.get("log_level", "INFO")))
        self.logger.handlers.clear()

        handler = logging.FileHandler(log_dir / "pipeline.json", mode="a")
        handler.setFormatter(logging.Formatter("%(message)s"))
        self.logger.addHandler(handler)

        console = logging.StreamHandler()
        console.setLevel(logging.WARNING)
        console.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
        self.logger.addHandler(console)

        self.spans: list[Span] = []

    def start_trace(self, session_id: str | None = None) -> str:
        trace_id = f"tr_{uuid.uuid4().hex[:12]}"
        _trace_id_var.set(trace_id)
        if session_id:
            _session_id_var.set(session_id)
        return trace_id

    def set_tier(self, tier: str):
        _tier_var.set(tier)

    @contextmanager
    def stage(self, stage: str, metadata: dict[str, Any] | None = None):
        trace_id = _trace_id_var.get() or f"tr_{uuid.uuid4().hex[:12]}"
        session_id = _session_id_var.get()
        tier = _tier_var.get()
        start = time.monotonic()

        log_entry = {
            "trace_id": trace_id,
            "session_id": session_id,
            "stage": f"{stage}:start",
            "tier": tier,
            "timestamp": time.isoformat(timespec="milliseconds"),
        }
        if metadata:
            log_entry["metadata"] = metadata
        self.logger.info(json.dumps(log_entry))

        try:
            yield
        finally:
            latency_ms = (time.monotonic() - start) * 1000
            end_entry = {
                "trace_id": trace_id,
                "session_id": session_id,
                "stage": stage,
                "tier": tier,
                "latency_ms": round(latency_ms, 1),
                "timestamp": time.isoformat(timespec="milliseconds"),
            }
            if metadata:
                end_entry["metadata"] = metadata
            self.logger.info(json.dumps(end_entry))

            self.spans.append(Span(
                trace_id=trace_id,
                session_id=session_id,
                stage=stage,
                tier=tier,
                latency_ms=round(latency_ms, 1),
                metadata=metadata or {},
            ))


tracer = Tracer()
