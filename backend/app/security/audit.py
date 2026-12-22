"""SQLite audit log, approval store and exactly-once ledger for irreversible actions."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.security.redact import redact

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, workflow_id TEXT, agent TEXT, tool TEXT,
  risk TEXT, verdict TEXT, outcome TEXT, args TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS approvals(
  id TEXT PRIMARY KEY, workflow_id TEXT, fingerprint TEXT, tool TEXT, args TEXT, risk TEXT, summary TEXT,
  status TEXT, created TEXT, decided TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS action_ledger(
  idem_key TEXT PRIMARY KEY, workflow_id TEXT, tool TEXT, state TEXT, started TEXT, finished TEXT, result TEXT);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def fingerprint(tool: str, args: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps([tool, args], sort_keys=True, default=str).encode()).hexdigest()


class AuditStore:
    def __init__(self, path: Path) -> None:
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(_SCHEMA)

    def _exec(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._db.execute(sql, params)
            self._db.commit()
            return cur

    # ---- audit ------------------------------------------------------------------
    def log(self, workflow_id: str, agent: str, tool: str, risk: str, verdict: str, outcome: str,
            args: dict, detail: str = "") -> None:
        self._exec("INSERT INTO audit_log(ts,workflow_id,agent,tool,risk,verdict,outcome,args,detail) VALUES(?,?,?,?,?,?,?,?,?)",
                   (now(), workflow_id, agent, tool, risk, verdict, outcome,
                    json.dumps(redact(args), default=str)[:2000], redact(detail)[:500] if isinstance(detail, str) else ""))

    def audit_rows(self, workflow_id: str) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._db.execute(
                "SELECT * FROM audit_log WHERE workflow_id=? ORDER BY id", (workflow_id,))]

    # ---- approvals --------------------------------------------------------------
    def request_approval(self, workflow_id: str, tool: str, args: dict, risk: str, summary: str) -> str:
        fp = fingerprint(tool, args)
        with self._lock:  # reuse an identical pending request instead of duplicating
            row = self._db.execute("SELECT id FROM approvals WHERE workflow_id=? AND fingerprint=? AND status='pending'",
                                   (workflow_id, fp)).fetchone()
        if row:
            return row["id"]
        aid = uuid.uuid4().hex[:12]
        self._exec("INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (aid, workflow_id, fp, tool, json.dumps(args, default=str), risk, summary, "pending", now(), None, None))
        return aid

    def get_approval(self, aid: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM approvals WHERE id=?", (aid,)).fetchone()
        return dict(row) if row else None

    def decide(self, aid: str, approve: bool, note: str = "") -> bool:
        """Human decision. Only the API layer calls this; agents are never given the AuditStore."""
        cur = self._exec("UPDATE approvals SET status=?, decided=?, note=? WHERE id=? AND status='pending'",
                         ("granted" if approve else "denied", now(), note[:300], aid))
        return cur.rowcount == 1

    def consume_approval(self, aid: str | None, workflow_id: str, tool: str, args: dict) -> bool:
        """Atomically spend a granted approval iff it matches this exact call. Single use."""
        if not aid:
            return False
        cur = self._exec(
            "UPDATE approvals SET status='used' WHERE id=? AND status='granted' AND workflow_id=? AND fingerprint=?",
            (aid, workflow_id, fingerprint(tool, args)))
        return cur.rowcount == 1

    def pending_approvals(self, workflow_id: str | None = None) -> list[dict]:
        with self._lock:
            q, p = "SELECT * FROM approvals WHERE status='pending'", ()
            if workflow_id:
                q, p = q + " AND workflow_id=?", (workflow_id,)
            return [dict(r) for r in self._db.execute(q, p)]

    def approval_history(self, workflow_id: str) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._db.execute(
                "SELECT * FROM approvals WHERE workflow_id=? ORDER BY created", (workflow_id,))]

    # ---- exactly-once ledger ----------------------------------------------------
    def begin_action(self, idem_key: str, workflow_id: str, tool: str) -> str:
        """Returns 'new' if this caller may execute, else the existing state ('started'|'done'|'failed')."""
        with self._lock:
            row = self._db.execute("SELECT state FROM action_ledger WHERE idem_key=?", (idem_key,)).fetchone()
            if row and row["state"] == "failed":  # recorded failure: allow a retry
                self._db.execute("UPDATE action_ledger SET state='started', started=? WHERE idem_key=?", (now(), idem_key))
                self._db.commit()
                return "new"
            if row:
                return row["state"]
            self._db.execute("INSERT INTO action_ledger VALUES(?,?,?,?,?,?,?)",
                             (idem_key, workflow_id, tool, "started", now(), None, None))
            self._db.commit()
            return "new"

    def action_state(self, idem_key: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT state FROM action_ledger WHERE idem_key=?", (idem_key,)).fetchone()
        return row["state"] if row else None

    def finish_action(self, idem_key: str, ok: bool, result: str) -> None:
        self._exec("UPDATE action_ledger SET state=?, finished=?, result=? WHERE idem_key=?",
                   ("done" if ok else "failed", now(), redact(result)[:1000], idem_key))

    def action_result(self, idem_key: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT result FROM action_ledger WHERE idem_key=?", (idem_key,)).fetchone()
        return row["result"] if row else None
