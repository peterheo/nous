"""Runtime handles and request typing for the synchronous chat turn."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from harness.config import Settings
from harness.jobs.worker import ActivityTracker
from harness.llm.client import LLMProvider
from harness.store.db import Database
from harness.tools.gateway import ToolGateway
from harness.tools.registry import ToolRegistry


@dataclass(frozen=True, slots=True)
class TurnDeps:
    """Runtime-only handles for one chat turn. Mirrors `agent.nodes.state.IterationDeps`."""

    database: Database
    settings: Settings
    llm: LLMProvider
    registry: ToolRegistry
    gateway: ToolGateway
    activity: ActivityTracker


class TurnRequest(Protocol):
    """The two fields `run_turn` reads off a request, without importing `api`."""

    session_id: str | None
    partition: Literal["personal", "work"] | None
    message: str
