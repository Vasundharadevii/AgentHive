"""Request / response models for the REST API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str
    llm_provider: str
    llm_model: str
    llm_mock: bool
    search_provider: str
    search_mock: bool
    demo_mode: bool
    langfuse_enabled: bool
    observability_message: str
    missing_keys: list[str]


class WorkflowCreated(BaseModel):
    workflow_id: str
    status: str


class WorkflowSummary(BaseModel):
    id: str
    user_request: str
    status: str
    current_agent: str | None = None
    file_name: str | None = None
    error: str | None = None
    llm_provider: str | None = None
    search_provider: str | None = None
    demo_mode: bool = False
    created_at: str
    updated_at: str


class WorkflowStatus(BaseModel):
    workflow: WorkflowSummary
    execution_status: str | None
    approval_status: str | None
    current_agent: str | None
    pending_nodes: list[str]
    iteration_count: int
    review_attempts: int
    human_revision_count: int
    draft_version: int
    execution_plan: dict[str, Any] | None
    errors: list[dict[str, Any]]
    execution_metadata: dict[str, Any]


class AgentEvent(BaseModel):
    id: int
    ts: str
    agent: str
    event_type: str
    task: str | None
    detail: Any = None
    duration_ms: int | None = None


class AgentStatus(BaseModel):
    agent: str
    status: Literal["pending", "running", "completed", "failed", "skipped", "waiting"]
    runs: int
    last_task: str | None = None
    last_duration_ms: int | None = None


class AgentActivity(BaseModel):
    workflow_id: str
    current_agent: str | None
    agents: list[AgentStatus]
    events: list[AgentEvent]
    reviewer_feedback: list[dict[str, Any]]


class ReportResponse(BaseModel):
    workflow_id: str
    draft: str | None
    draft_version: int
    final_report: str | None
    approval_status: str | None
    reviewer_feedback: list[dict[str, Any]]
    human_feedback: list[dict[str, Any]]


class ApprovalRequest(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str | None = Field(default=None, max_length=2000)


class FeedbackRequest(BaseModel):
    feedback: str = Field(min_length=3, max_length=4000)


class ActionAccepted(BaseModel):
    workflow_id: str
    accepted: bool = True
    message: str
