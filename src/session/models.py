"""Session state data models."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, ConfigDict


class TurnHistory(BaseModel):
    turn: int
    summary: str
    tier: str


class SessionState(BaseModel):
    model_config = ConfigDict(json_encoders={datetime: lambda v: v.isoformat()})

    session_id: str
    active_goal: str = ""
    turn_count: int = 0
    context_window_boundary: int = 0
    turn_history: list[TurnHistory] = Field(default_factory=list)
    session_start: datetime = Field(default_factory=datetime.utcnow)
    last_active: datetime = Field(default_factory=datetime.utcnow)

    def add_turn(self, summary: str, tier: str, tokens_used: int = 0):
        self.turn_count += 1
        self.turn_history.append(TurnHistory(turn=self.turn_count, summary=summary, tier=tier))
        self.context_window_boundary += tokens_used
        self.last_active = datetime.utcnow()

    def to_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json")

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "SessionState":
        if "session_start" in data and isinstance(data["session_start"], str):
            data["session_start"] = datetime.fromisoformat(data["session_start"])
        if "last_active" in data and isinstance(data["last_active"], str):
            data["last_active"] = datetime.fromisoformat(data["last_active"])
        return cls(**data)
