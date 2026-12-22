"""TaskService: starts, pauses (approval), resumes, cancels and recovers assistant tasks."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any

from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from app.assistant_graph.agents import AGENT_SPECS
from app.assistant_graph.graph import GraphDeps, build_assistant_graph
from app.state import ExecutionStatus

logger = logging.getLogger(__name__)


def executor_permissions() -> dict[str, set[str]]:
    perms = {n: set(s.servers) for n, s in AGENT_SPECS.items()}
    perms["verification"] = {"fs", "documents", "desktop"}  # read-only checks
    return perms


class TaskError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class TaskService:
    def __init__(self, deps: GraphDeps, checkpointer: Any, timeout_s: int = 900, recursion_limit: int = 80) -> None:
        self.d = deps
        self.store = deps.store
        self.graph = build_assistant_graph(deps, checkpointer)
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()
        self._timeout, self._rec = timeout_s, recursion_limit
        self.on_finish = None  # callable(task_id, status, final_answer)
        n = self.store.mark_stale_running_as_interrupted()
        if n:
            logger.warning("%d task(s) were mid-run at startup; resumable (irreversible steps are never re-run).", n)

    def _cfg(self, tid: str) -> dict:
        return {"configurable": {"thread_id": tid}, "recursion_limit": self._rec}

    def start(self, request: str, memory: str = "") -> str:
        request = request.strip()
        if len(request) < 3:
            raise TaskError("Please describe the task.", 422)
        tid = uuid.uuid4().hex[:12]
        self.store.create_workflow(tid, request, None, self.d.llm.provider, "mcp", self.d.llm.is_mock)
        self.d.cancel_flags[tid] = threading.Event()
        self.store.add_event(tid, "system", "started", "Task created")
        self._launch(tid, {"task_id": tid, "user_request": request, "memory": memory, "step_results": [],
                           "tool_calls": [], "errors": [], "status": "running"})
        return tid

    def decide(self, tid: str, decision: str, note: str = "") -> None:
        rec = self._require(tid)
        if rec["status"] != ExecutionStatus.AWAITING_APPROVAL:
            raise TaskError(f"Task is '{rec['status']}', not awaiting approval.", 409)
        if decision not in ("approve", "deny"):
            raise TaskError("decision must be 'approve' or 'deny'.", 422)
        self.store.add_event(tid, "human", "submitted", "Approval decision", {"decision": decision})
        self._launch(tid, Command(resume={"decision": decision, "note": note}))

    def resume(self, tid: str) -> None:
        rec = self._require(tid)
        if rec["status"] not in (ExecutionStatus.INTERRUPTED, ExecutionStatus.FAILED):
            raise TaskError(f"Task is '{rec['status']}' and cannot be resumed.", 409)
        if not self.graph.get_state(self._cfg(tid)).next:
            raise TaskError("No pending checkpoint to resume from.", 409)
        self.d.cancel_flags.setdefault(tid, threading.Event()).clear()
        self.store.add_event(tid, "system", "resumed", "Resume from checkpoint")
        self._launch(tid, None)

    def cancel(self, tid: str) -> None:
        rec = self._require(tid)
        self.d.cancel_flags.setdefault(tid, threading.Event()).set()
        if rec["status"] == ExecutionStatus.AWAITING_APPROVAL:  # nothing is running; deny and finish
            self.decide(tid, "deny", "task cancelled")
        self.store.add_event(tid, "human", "submitted", "Cancel requested")

    # ------------------------------------------------------------------ queries
    def _require(self, tid: str) -> dict:
        rec = self.store.get_workflow(tid)
        if not rec:
            raise TaskError("Task not found.", 404)
        return rec

    def get(self, tid: str) -> dict:
        rec = self._require(tid)
        values = dict(self.graph.get_state(self._cfg(tid)).values or {})
        return {**rec, "plan": values.get("plan"), "step_results": values.get("step_results", []),
                "pending_approval": values.get("pending_approval"), "final_answer": values.get("final_answer"),
                "verification": values.get("verification", []), "task_status": values.get("status")}

    def wait(self, tid: str, timeout: float = 60) -> None:
        t = self._threads.get(tid)
        if t:
            t.join(timeout)

    # ------------------------------------------------------------------ execution
    def _launch(self, tid: str, graph_input: Any) -> None:
        with self._lock:
            t = self._threads.get(tid)
            if t and t.is_alive():
                raise TaskError("Task is already running.", 409)
            self.store.update_workflow(tid, status=ExecutionStatus.RUNNING, error=None)
            t = threading.Thread(target=self._execute, args=(tid, graph_input), daemon=True, name=f"task-{tid}")
            self._threads[tid] = t
            t.start()

    def _execute(self, tid: str, graph_input: Any) -> None:
        started = time.perf_counter()
        error = None
        try:
            self.graph.invoke(graph_input, self._cfg(tid))
            snap = self.graph.get_state(self._cfg(tid))
            vals = snap.values or {}
            if snap.interrupts or "approval" in (snap.next or ()):
                status = ExecutionStatus.AWAITING_APPROVAL
                self.store.update_workflow(tid, current_agent="human")
            else:
                status = vals.get("status", "failed")
                if status in ("failed", "partial"):
                    error = "; ".join((vals.get("errors") or [])[-2:]) or None
        except GraphRecursionError:
            status, error = "failed", "Maximum graph steps exceeded."
        except Exception as exc:
            status, error = "failed", f"{type(exc).__name__}: {str(exc)[:300]}"
            logger.exception("Task %s crashed", tid)
        self.store.update_workflow(tid, status=status, error=error)
        if self.on_finish and status != ExecutionStatus.AWAITING_APPROVAL:
            try:
                vals = self.graph.get_state(self._cfg(tid)).values or {}
                self.on_finish(tid, status, vals.get("final_answer") or error or "")
            except Exception:
                logger.exception("on_finish hook failed")
        self.store.add_event(tid, "system", status, "Run ended", {"error": error} if error else None,
                            int((time.perf_counter() - started) * 1000))
