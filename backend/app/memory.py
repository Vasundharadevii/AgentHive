"""Conversation memory and user preferences (SQLite)."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.security.redact import redact_text

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY, title TEXT, created TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT, role TEXT,
  content TEXT, task_id TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS preferences(key TEXT PRIMARY KEY, value TEXT);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MemoryStore:
    def __init__(self, path: Path) -> None:
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(_SCHEMA)

    def _x(self, sql, p=()):
        with self._lock:
            c = self._db.execute(sql, p)
            self._db.commit()
            return c

    def _q(self, sql, p=()):
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, p)]

    def ensure_conversation(self, cid: str | None, first_message: str) -> str:
        if cid and self._q("SELECT 1 FROM conversations WHERE id=?", (cid,)):
            self._x("UPDATE conversations SET updated=? WHERE id=?", (_now(), cid))
            return cid
        cid = uuid.uuid4().hex[:12]
        self._x("INSERT INTO conversations VALUES(?,?,?,?)", (cid, first_message[:60], _now(), _now()))
        return cid

    def add_message(self, cid: str, role: str, content: str, task_id: str | None = None) -> None:
        self._x("INSERT INTO messages(conversation_id,role,content,task_id,ts) VALUES(?,?,?,?,?)",
                (cid, role, redact_text(content)[:8000], task_id, _now()))

    def conversations(self, limit: int = 50) -> list[dict]:
        return self._q("SELECT * FROM conversations ORDER BY updated DESC LIMIT ?", (limit,))

    def messages(self, cid: str) -> list[dict]:
        return self._q("SELECT * FROM messages WHERE conversation_id=? ORDER BY id", (cid,))

    def conversation_for_task(self, task_id: str) -> str | None:
        r = self._q("SELECT conversation_id FROM messages WHERE task_id=? LIMIT 1", (task_id,))
        return r[0]["conversation_id"] if r else None

    def set_preference(self, key: str, value: str) -> None:
        self._x("INSERT INTO preferences VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key[:60], redact_text(value)[:500]))

    def delete_preference(self, key: str) -> None:
        self._x("DELETE FROM preferences WHERE key=?", (key,))

    def preferences(self) -> dict[str, str]:
        return {r["key"]: r["value"] for r in self._q("SELECT * FROM preferences")}

    def context_for_prompt(self, cid: str, max_chars: int = 700) -> str:
        """Compact memory: preferences + the last few turns (token-cheap)."""
        prefs = "\n".join(f"- {k}: {v}" for k, v in self.preferences().items())
        recent = self.messages(cid)[-4:]
        hist = "\n".join(f"{m['role']}: {m['content'][:150]}" for m in recent)
        return (f"Preferences:\n{prefs}\n" if prefs else "") + (f"Recent conversation:\n{hist}" if hist else "")[:max_chars]
