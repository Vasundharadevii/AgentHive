"""SQLite store for workflow records and agent execution events.

LangGraph checkpoints (agent state) live in a separate SQLite database managed by
`SqliteSaver`; this store holds the workflow index and the activity log that the
UI shows. Every event is written by the node that actually executed.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS workflows (
    id TEXT PRIMARY KEY,
    user_request TEXT NOT NULL,
    status TEXT NOT NULL,
    current_agent TEXT,
    file_name TEXT,
    error TEXT,
    llm_provider TEXT,
    search_provider TEXT,
    demo_mode INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id TEXT NOT NULL,
    ts TEXT NOT NULL,
    agent TEXT NOT NULL,
    event_type TEXT NOT NULL,
    task TEXT,
    detail TEXT,
    duration_ms INTEGER
);
CREATE INDEX IF NOT EXISTS idx_events_wf ON events(workflow_id, id);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class WorkflowStore:
    def __init__(self, db_path: Path | str) -> None:
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    # ------------------------------------------------------------ workflows
    def create_workflow(
        self, workflow_id: str, user_request: str, file_name: str | None,
        llm_provider: str, search_provider: str, demo_mode: bool,
    ) -> None:
        now = _now()
        with self._lock:
            self._conn.execute(
                "INSERT INTO workflows (id, user_request, status, file_name, llm_provider, search_provider,"
                " demo_mode, created_at, updated_at) VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, ?)",
                (workflow_id, user_request, file_name, llm_provider, search_provider, int(demo_mode), now, now),
            )
            self._conn.commit()

    def update_workflow(self, workflow_id: str, **fields: Any) -> None:
        allowed = {"status", "current_agent", "error"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return
        updates["updated_at"] = _now()
        assignments = ", ".join(f"{k} = ?" for k in updates)
        with self._lock:
            self._conn.execute(
                f"UPDATE workflows SET {assignments} WHERE id = ?", (*updates.values(), workflow_id)
            )
            self._conn.commit()

    def get_workflow(self, workflow_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM workflows WHERE id = ?", (workflow_id,)).fetchone()
        return dict(row) if row else None

    def list_workflows(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM workflows ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_stale_running_as_interrupted(self) -> int:
        """On startup: workflows that were mid-run when the server stopped can be resumed."""
        with self._lock:
            cursor = self._conn.execute(
                "UPDATE workflows SET status = 'interrupted', updated_at = ? WHERE status IN ('running', 'queued')",
                (_now(),),
            )
            self._conn.commit()
            return cursor.rowcount

    # ------------------------------------------------------------ events
    def add_event(
        self, workflow_id: str, agent: str, event_type: str,
        task: str | None = None, detail: Any = None, duration_ms: int | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO events (workflow_id, ts, agent, event_type, task, detail, duration_ms)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (workflow_id, _now(), agent, event_type, task,
                 json.dumps(detail, default=str) if detail is not None else None, duration_ms),
            )
            self._conn.commit()

    def list_events(self, workflow_id: str, after_id: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM events WHERE workflow_id = ? AND id > ? ORDER BY id", (workflow_id, after_id)
            ).fetchall()
        events = []
        for row in rows:
            event = dict(row)
            event["detail"] = json.loads(event["detail"]) if event["detail"] else None
            events.append(event)
        return events

    def close(self) -> None:
        with self._lock:
            self._conn.close()
