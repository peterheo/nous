"""Planning System - Phase 2 component (complex tier only)."""

from __future__ import annotations

from src.config import get_config


class Planner:
    """Generate structured execution plans for complex-tier requests.

    400-token cap, JSON output with checkpoint flags.
    """

    def __init__(self):
        self._max_tokens = get_config().get("token_caps.plan", 400)

    def plan(self, task: str, context: str) -> str:
        """Generate structured plan. Returns JSON string."""
        # Phase 2: implement 7B plan generation
        return ""


planner: Planner | None = None


def get_planner() -> Planner:
    global planner
    if planner is None:
        planner = Planner()
    return planner
