"""Persistent LangGraph checkpointer (SQLite)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver


def build_checkpointer(db_path: Path | str) -> SqliteSaver:
    """SQLite-backed checkpointer. The connection is shared across the API's worker
    threads; SqliteSaver serialises access with its own lock."""
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    saver = SqliteSaver(conn)
    saver.setup()
    return saver
