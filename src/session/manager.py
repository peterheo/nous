"""Session State Manager - SQLite-backed session tracking."""

import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import sqlite3

from src.config import get_config
from .models import SessionState


class SessionManager:
    """Manage session state with SQLite persistence."""

    def __init__(self):
        config = get_config().section("session")
        self._db_path = Path(config.get("db_path", "./data/sessions.db"))
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._expiry_hours = config.get("expiry_hours", 24)
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._get_conn() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    state JSON NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_sessions_updated
                ON sessions(updated_at)
            """)
            conn.commit()

    def create_session(self, active_goal: str = "") -> SessionState:
        session_id = f"sess_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
        state = SessionState(session_id=session_id, active_goal=active_goal)
        with self._get_conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO sessions (session_id, state, updated_at) VALUES (?, ?, ?)",
                (session_id, json.dumps(state.to_json()), datetime.utcnow().isoformat()),
            )
            conn.commit()
        return state

    def get_session(self, session_id: str) -> SessionState | None:
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT state, updated_at FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        if not row:
            return None
        updated = datetime.fromisoformat(row["updated_at"])
        if datetime.utcnow() - updated > timedelta(hours=self._expiry_hours):
            return None
        return SessionState.from_json(json.loads(row["state"]))

    def update_session(self, state: SessionState):
        state.last_active = datetime.utcnow()
        with self._get_conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO sessions (session_id, state, updated_at) VALUES (?, ?, ?)",
                (state.session_id, json.dumps(state.to_json()), datetime.utcnow().isoformat()),
            )
            conn.commit()

    def update_goal(self, session_id: str, new_goal: str) -> SessionState | None:
        state = self.get_session(session_id)
        if state:
            state.active_goal = new_goal
            self.update_session(state)
        return state

    def expire_sessions(self) -> list[str]:
        cutoff = datetime.utcnow() - timedelta(hours=self._expiry_hours)
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT session_id FROM sessions WHERE updated_at < ?",
                (cutoff.isoformat(),),
            ).fetchall()
            expired_ids = [row["session_id"] for row in rows]
            for sid in expired_ids:
                conn.execute("DELETE FROM sessions WHERE session_id = ?", (sid,))
            conn.commit()
        return expired_ids


session_manager = SessionManager()
