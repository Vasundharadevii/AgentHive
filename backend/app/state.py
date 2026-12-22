"""Shared LangGraph state for AgentHive.

All agents read from and write to this single state object. Reducers are used
for fields that parallel branches (Researcher + Analyst) may update in the
same super-step, so concurrent writes merge instead of conflicting.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict


def take_latest(_old: Any, new: Any) -> Any:
    """Reducer: last writer wins (safe for parallel branches)."""
    return new


def merge_dicts(old: dict | None, new: dict | None) -> dict:
    """Reducer: shallow-merge dictionaries."""
    merged = dict(old or {})
    merged.update(new or {})
    return merged


class AgentHiveState(TypedDict, total=False):
    # Identity & input
    conversation_id: str
    user_request: str
    uploaded_file_metadata: dict | None

    # Supervisor planning & control
    execution_plan: dict | None
    research_tasks: list[str]
    next_action: str
    revision_target: str | None
    revision_instructions: str | None

    # Specialist outputs
    research_results: dict | None
    analysis_results: dict | None
    writer_draft: str | None
    draft_version: int

    # Review & approval
    reviewer_feedback: Annotated[list[dict], operator.add]
    review_attempts: int
    human_feedback: Annotated[list[dict], operator.add]
    human_revision_count: int
    approval_status: str
    final_report: str | None

    # Execution bookkeeping
    current_agent: Annotated[str, take_latest]
    execution_status: Annotated[str, take_latest]
    iteration_count: int
    errors: Annotated[list[dict], operator.add]
    execution_metadata: Annotated[dict, merge_dicts]


class ExecutionStatus:
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    REJECTED = "rejected"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class ApprovalStatus:
    NOT_REQUESTED = "not_requested"
    PENDING = "pending"
    APPROVED = "approved"
    CHANGES_REQUESTED = "changes_requested"
    REJECTED = "rejected"


class Actions:
    """Values the Supervisor writes to `next_action`; consumed by routing."""

    RESEARCH = "research"
    ANALYZE = "analyze"
    RESEARCH_AND_ANALYZE = "research_and_analyze"
    WRITE = "write"
    REVIEW = "review"
    HUMAN_APPROVAL = "human_approval"
    FINALIZE = "finalize"
    END_REJECTED = "end_rejected"
    FAIL = "fail"
