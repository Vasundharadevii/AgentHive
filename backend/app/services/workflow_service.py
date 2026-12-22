"""Runs, pauses and resumes AgentHive workflows.

Each run executes the compiled graph in a background thread. The graph state is
checkpointed to SQLite after every super-step, so:
- a workflow paused for human approval survives API restarts, and
- a workflow whose process died mid-run can be resumed from its last checkpoint.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from app.agents.base import AgentDependencies
from app.config import Settings
from app.graph.builder import build_graph
from app.state import ApprovalStatus, ExecutionStatus
from app.tools.data_analysis import ALLOWED_EXTENSIONS, DatasetError, load_dataset, profile_dataset

logger = logging.getLogger(__name__)


class WorkflowError(Exception):
    """Domain error with an HTTP-friendly status code."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


class WorkflowService:
    def __init__(self, deps: AgentDependencies, checkpointer: Any) -> None:
        self.deps = deps
        self.settings: Settings = deps.settings
        self.store = deps.store
        self.graph = build_graph(deps, checkpointer)
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()
        recovered = self.store.mark_stale_running_as_interrupted()
        if recovered:
            logger.warning("%d workflow(s) were mid-run at startup and are now resumable.", recovered)

    # ------------------------------------------------------------------ helpers
    def _config(self, workflow_id: str) -> dict[str, Any]:
        return {
            "configurable": {
                "thread_id": workflow_id,
                "deadline_ts": time.time() + self.settings.workflow_timeout_seconds,
            },
            "recursion_limit": self.settings.graph_recursion_limit,
        }

    def _save_upload(self, workflow_id: str, filename: str, content: bytes) -> dict[str, Any]:
        suffix = Path(filename).suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            raise WorkflowError(f"Unsupported file type '{suffix}'. Upload a CSV or Excel file.", 415)
        if not content:
            raise WorkflowError("The uploaded file is empty.", 400)
        limit = self.settings.max_upload_mb * 1024 * 1024
        if len(content) > limit:
            raise WorkflowError(f"File exceeds the {self.settings.max_upload_mb} MB limit.", 413)
        safe_name = _SAFE_NAME.sub("_", Path(filename).name)[:100] or f"dataset{suffix}"
        target_dir = self.settings.upload_dir / workflow_id
        target_dir.mkdir(parents=True, exist_ok=True)
        path = target_dir / safe_name
        path.write_bytes(content)
        try:
            df = load_dataset(path, self.settings.max_dataset_rows)
        except DatasetError as exc:
            path.unlink(missing_ok=True)
            raise WorkflowError(f"Invalid dataset: {exc}", 422) from exc
        return {"original_name": safe_name, "stored_path": str(path), "size_bytes": len(content),
                "profile": profile_dataset(df, safe_name)}

    # ------------------------------------------------------------------ commands
    def start(self, user_request: str, upload: tuple[str, bytes] | None = None) -> str:
        user_request = user_request.strip()
        if len(user_request) < 10:
            raise WorkflowError("Please describe the task in at least 10 characters.", 422)
        workflow_id = uuid.uuid4().hex[:12]
        file_meta = self._save_upload(workflow_id, *upload) if upload else None
        self.store.create_workflow(
            workflow_id, user_request, file_meta["original_name"] if file_meta else None,
            self.deps.llm.provider, self.deps.search.provider,
            self.deps.llm.is_mock or self.deps.search.is_mock,
        )
        initial_state = {
            "conversation_id": workflow_id,
            "user_request": user_request,
            "uploaded_file_metadata": file_meta,
            "execution_plan": None,
            "research_tasks": [],
            "research_results": None,
            "analysis_results": None,
            "writer_draft": None,
            "draft_version": 0,
            "reviewer_feedback": [],
            "review_attempts": 0,
            "human_feedback": [],
            "human_revision_count": 0,
            "approval_status": ApprovalStatus.NOT_REQUESTED,
            "final_report": None,
            "current_agent": "supervisor",
            "execution_status": ExecutionStatus.RUNNING,
            "iteration_count": 0,
            "errors": [],
            "execution_metadata": {
                "llm": self.deps.llm.describe(),
                "search_provider": self.deps.search.provider,
                "demo_mode": self.deps.llm.is_mock or self.deps.search.is_mock,
                "langfuse_enabled": self.deps.observability.enabled,
                "trace_id": self.deps.observability.trace_id_for(workflow_id),
            },
        }
        self.store.add_event(workflow_id, "system", "started", "Workflow created",
                             {"file": file_meta["original_name"] if file_meta else None})
        self._launch(workflow_id, initial_state, "workflow.start")
        return workflow_id

    def submit_decision(self, workflow_id: str, decision: str, feedback: str | None = None) -> None:
        record = self._require(workflow_id)
        if record["status"] != ExecutionStatus.AWAITING_APPROVAL:
            raise WorkflowError(f"Workflow is '{record['status']}', not awaiting approval.", 409)
        if decision == "request_changes":
            if not feedback or len(feedback.strip()) < 3:
                raise WorkflowError("Feedback text is required when requesting changes.", 422)
            values = self.get_state(workflow_id)
            if values.get("human_revision_count", 0) >= self.settings.max_human_revisions:
                raise WorkflowError(
                    f"Maximum of {self.settings.max_human_revisions} revision rounds reached; approve or reject.", 409)
        self.store.add_event(workflow_id, "human", "submitted", "Approval decision",
                             {"decision": decision, "feedback": (feedback or "")[:500]})
        self._launch(workflow_id, Command(resume={"decision": decision, "feedback": feedback or ""}),
                     "workflow.resume_after_approval")

    def resume(self, workflow_id: str) -> None:
        """Continue an interrupted (crashed / server-restarted) workflow from its last checkpoint."""
        record = self._require(workflow_id)
        if record["status"] == ExecutionStatus.AWAITING_APPROVAL:
            raise WorkflowError("Workflow is waiting for a human decision; submit approval or feedback.", 409)
        if record["status"] not in (ExecutionStatus.INTERRUPTED, ExecutionStatus.FAILED):
            raise WorkflowError(f"Workflow is '{record['status']}' and cannot be resumed.", 409)
        snapshot = self.graph.get_state({"configurable": {"thread_id": workflow_id}})
        if not snapshot.next:
            raise WorkflowError("No pending checkpoint to resume from.", 409)
        self.store.add_event(workflow_id, "system", "resumed", "Resume from checkpoint",
                             {"next_nodes": list(snapshot.next)})
        self._launch(workflow_id, None, "workflow.resume_from_checkpoint")

    # ------------------------------------------------------------------ queries
    def _require(self, workflow_id: str) -> dict[str, Any]:
        record = self.store.get_workflow(workflow_id)
        if not record:
            raise WorkflowError("Workflow not found.", 404)
        return record

    def get_record(self, workflow_id: str) -> dict[str, Any]:
        return self._require(workflow_id)

    def get_state(self, workflow_id: str) -> dict[str, Any]:
        self._require(workflow_id)
        snapshot = self.graph.get_state({"configurable": {"thread_id": workflow_id}})
        return dict(snapshot.values or {})

    def pending_nodes(self, workflow_id: str) -> list[str]:
        snapshot = self.graph.get_state({"configurable": {"thread_id": workflow_id}})
        return list(snapshot.next or [])

    def wait(self, workflow_id: str, timeout: float = 60) -> None:
        thread = self._threads.get(workflow_id)
        if thread:
            thread.join(timeout)

    # ------------------------------------------------------------------ execution
    def _launch(self, workflow_id: str, graph_input: Any, run_name: str) -> None:
        with self._lock:
            existing = self._threads.get(workflow_id)
            if existing and existing.is_alive():
                raise WorkflowError("Workflow is already running.", 409)
            self.store.update_workflow(workflow_id, status=ExecutionStatus.RUNNING, error=None)
            thread = threading.Thread(target=self._execute, args=(workflow_id, graph_input, run_name),
                                      name=f"wf-{workflow_id}", daemon=True)
            self._threads[workflow_id] = thread
            thread.start()

    def _execute(self, workflow_id: str, graph_input: Any, run_name: str) -> None:
        config = self._config(workflow_id)
        obs = self.deps.observability
        started = time.perf_counter()
        try:
            with obs.workflow_trace(workflow_id, run_name, input={"workflow_id": workflow_id}) as span:
                self.graph.invoke(graph_input, config)
                status, error = self._final_status(workflow_id)
                span.update(output={"status": status})
        except GraphRecursionError:
            status, error = ExecutionStatus.FAILED, "Maximum graph execution steps exceeded."
            logger.error("Workflow %s hit the recursion limit", workflow_id)
        except Exception as exc:
            status, error = ExecutionStatus.FAILED, f"{type(exc).__name__}: {str(exc)[:300]}"
            logger.exception("Workflow %s crashed", workflow_id)
        finally:
            obs.flush()
        duration = int((time.perf_counter() - started) * 1000)
        self.store.update_workflow(workflow_id, status=status, error=error)
        event_type = "awaiting_approval" if status == ExecutionStatus.AWAITING_APPROVAL else status
        self.store.add_event(workflow_id, "system", event_type, f"Run '{run_name}' ended",
                             {"error": error} if error else None, duration)

    def _final_status(self, workflow_id: str) -> tuple[str, str | None]:
        snapshot = self.graph.get_state({"configurable": {"thread_id": workflow_id}})
        values = snapshot.values or {}
        if snapshot.interrupts or "human_approval" in (snapshot.next or ()):
            self.store.update_workflow(workflow_id, current_agent="human_approval")
            return ExecutionStatus.AWAITING_APPROVAL, None
        status = values.get("execution_status", ExecutionStatus.FAILED)
        error = None
        if status == ExecutionStatus.FAILED:
            fatal = [e["message"] for e in values.get("errors", []) if not e.get("recoverable", True)]
            error = fatal[-1] if fatal else "Workflow failed."
        return status, error
