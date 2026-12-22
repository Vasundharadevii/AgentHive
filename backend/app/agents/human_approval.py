"""Human-in-the-loop approval and terminal nodes."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from app.agents.base import AgentDependencies, error_entry
from app.state import AgentHiveState, ApprovalStatus, ExecutionStatus

VALID_DECISIONS = {"approve", "request_changes", "reject"}


class HumanApprovalNode:
    """Pauses the graph with `interrupt()`; the checkpoint is persisted in SQLite.

    LangGraph re-executes this node from the top when resumed, so nothing with
    side effects happens before `interrupt()`. The "awaiting approval" event is
    written by the WorkflowService when it observes the interrupt.
    """

    name = "human_approval"

    def __init__(self, deps: AgentDependencies) -> None:
        self.deps = deps

    def __call__(self, state: AgentHiveState, config: RunnableConfig) -> dict[str, Any]:
        latest_review = (state.get("reviewer_feedback") or [{}])[-1]
        decision = interrupt({
            "type": "approval_request",
            "draft_version": state.get("draft_version"),
            "reviewer_decision": latest_review.get("decision"),
            "reviewer_summary": latest_review.get("summary"),
            "review_limit_reached": bool((state.get("execution_metadata") or {}).get("review_limit_reached")),
        })
        workflow_id = state["conversation_id"]
        choice = str((decision or {}).get("decision", "")).lower()
        feedback = str((decision or {}).get("feedback") or "").strip()
        if choice not in VALID_DECISIONS:
            # Invalid resume payload: stay pending; the supervisor will re-request approval.
            self.deps.store.add_event(workflow_id, self.name, "failed", "Human decision",
                                      {"error": f"Invalid decision '{choice}'"})
            return {"approval_status": ApprovalStatus.PENDING, "current_agent": self.name,
                    "errors": [error_entry(self.name, f"Invalid human decision '{choice}'")]}

        self.deps.store.add_event(workflow_id, self.name, "completed", "Human decision",
                                  {"decision": choice, "feedback": feedback[:500]})
        update: dict[str, Any] = {"current_agent": self.name, "execution_status": ExecutionStatus.RUNNING}
        if choice == "approve":
            update["approval_status"] = ApprovalStatus.APPROVED
        elif choice == "reject":
            update["approval_status"] = ApprovalStatus.REJECTED
        else:
            update["approval_status"] = ApprovalStatus.CHANGES_REQUESTED
            update["human_feedback"] = [{
                "feedback": feedback or "Please improve the report.",
                "draft_version": state.get("draft_version"),
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }]
        return update


def make_terminal_node(deps: AgentDependencies, name: str):
    """Finalize / rejected / failed end states."""

    def node(state: AgentHiveState) -> dict[str, Any]:
        workflow_id = state["conversation_id"]
        if name == "finalize":
            update = {"final_report": state.get("writer_draft"), "execution_status": ExecutionStatus.COMPLETED,
                      "approval_status": ApprovalStatus.APPROVED}
        elif name == "rejected":
            update = {"execution_status": ExecutionStatus.REJECTED, "approval_status": ApprovalStatus.REJECTED}
        else:
            update = {"execution_status": ExecutionStatus.FAILED}
        deps.store.add_event(workflow_id, name, "completed", f"Workflow {update['execution_status']}")
        return {**update, "current_agent": name}

    node.__name__ = name
    return node
