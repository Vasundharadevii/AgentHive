from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import FileResponse

from app.api.dependencies import get_container
from app.schemas.api import (
    ActionAccepted,
    AgentActivity,
    AgentEvent,
    AgentStatus,
    ApprovalRequest,
    FeedbackRequest,
    ReportResponse,
    WorkflowCreated,
    WorkflowStatus,
    WorkflowSummary,
)
from app.services.container import Container
from app.services.report_export import build_markdown, build_pdf
from app.services.workflow_service import WorkflowError

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/workflows", tags=["workflows"])

AGENTS = ["supervisor", "researcher", "analyst", "writer", "reviewer", "human_approval"]
_CHART_NAME = re.compile(r"^[a-z0-9_]{1,80}\.png$")


def _raise(exc: WorkflowError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


def _summary(record: dict[str, Any]) -> WorkflowSummary:
    return WorkflowSummary(**{**record, "demo_mode": bool(record.get("demo_mode"))})


def _load(container: Container, workflow_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        record = container.workflows.get_record(workflow_id)
        return record, container.workflows.get_state(workflow_id)
    except WorkflowError as exc:
        _raise(exc)
        raise  # unreachable


# ---------------------------------------------------------------- commands
@router.post("", response_model=WorkflowCreated, status_code=status.HTTP_202_ACCEPTED)
async def start_workflow(
    request: str = Form(..., min_length=10, max_length=4000),
    file: UploadFile | None = File(default=None),
    container: Container = Depends(get_container),
) -> WorkflowCreated:
    upload = None
    if file is not None and file.filename:
        limit = container.settings.max_upload_mb * 1024 * 1024
        content = await file.read(limit + 1)
        upload = (file.filename, content)
    try:
        workflow_id = container.workflows.start(request, upload)
    except WorkflowError as exc:
        _raise(exc)
    logger.info("Workflow %s started (file=%s)", workflow_id, bool(upload))
    return WorkflowCreated(workflow_id=workflow_id, status="running")


@router.post("/{workflow_id}/approval", response_model=ActionAccepted, status_code=status.HTTP_202_ACCEPTED)
def submit_approval(workflow_id: str, body: ApprovalRequest,
                    container: Container = Depends(get_container)) -> ActionAccepted:
    try:
        container.workflows.submit_decision(workflow_id, body.decision, body.comment)
    except WorkflowError as exc:
        _raise(exc)
    return ActionAccepted(workflow_id=workflow_id, message=f"Decision '{body.decision}' submitted; workflow resuming.")


@router.post("/{workflow_id}/feedback", response_model=ActionAccepted, status_code=status.HTTP_202_ACCEPTED)
def submit_feedback(workflow_id: str, body: FeedbackRequest,
                    container: Container = Depends(get_container)) -> ActionAccepted:
    try:
        container.workflows.submit_decision(workflow_id, "request_changes", body.feedback)
    except WorkflowError as exc:
        _raise(exc)
    return ActionAccepted(workflow_id=workflow_id, message="Revision feedback submitted; workflow resuming.")


@router.post("/{workflow_id}/resume", response_model=ActionAccepted, status_code=status.HTTP_202_ACCEPTED)
def resume_workflow(workflow_id: str, container: Container = Depends(get_container)) -> ActionAccepted:
    try:
        container.workflows.resume(workflow_id)
    except WorkflowError as exc:
        _raise(exc)
    return ActionAccepted(workflow_id=workflow_id, message="Workflow resumed from last checkpoint.")


# ---------------------------------------------------------------- queries
@router.get("", response_model=list[WorkflowSummary])
def list_workflows(limit: int = Query(default=50, ge=1, le=200),
                   container: Container = Depends(get_container)) -> list[WorkflowSummary]:
    return [_summary(r) for r in container.deps.store.list_workflows(limit)]


@router.get("/{workflow_id}", response_model=WorkflowStatus)
def get_status(workflow_id: str, container: Container = Depends(get_container)) -> WorkflowStatus:
    record, state = _load(container, workflow_id)
    return WorkflowStatus(
        workflow=_summary(record),
        execution_status=state.get("execution_status"),
        approval_status=state.get("approval_status"),
        current_agent=record.get("current_agent") or state.get("current_agent"),
        pending_nodes=container.workflows.pending_nodes(workflow_id),
        iteration_count=state.get("iteration_count", 0),
        review_attempts=state.get("review_attempts", 0),
        human_revision_count=state.get("human_revision_count", 0),
        draft_version=state.get("draft_version", 0),
        execution_plan=state.get("execution_plan"),
        errors=state.get("errors", []),
        execution_metadata=state.get("execution_metadata", {}),
    )


@router.get("/{workflow_id}/agents", response_model=AgentActivity)
def get_agent_activity(workflow_id: str, after_id: int = Query(default=0, ge=0),
                       container: Container = Depends(get_container)) -> AgentActivity:
    record, state = _load(container, workflow_id)
    all_events = container.deps.store.list_events(workflow_id)
    plan = state.get("execution_plan") or {}
    finished = record["status"] in ("completed", "rejected", "failed")
    agents: list[AgentStatus] = []
    for agent in AGENTS:
        mine = [e for e in all_events if e["agent"] == agent and e["event_type"] in ("started", "completed", "failed")]
        runs = max(sum(1 for e in mine if e["event_type"] == "started"),
                   sum(1 for e in mine if e["event_type"] != "started"))
        last = mine[-1] if mine else None
        if agent == "human_approval" and record["status"] == "awaiting_approval":
            agent_status = "waiting"
        elif last is None:
            skipped = (agent == "researcher" and plan and not plan.get("needs_research")) or \
                      (agent == "analyst" and plan and not plan.get("needs_analysis")) or finished
            agent_status = "skipped" if skipped else "pending"
        elif last["event_type"] == "started":
            agent_status = "running" if record["status"] == "running" else "failed"
        else:
            agent_status = last["event_type"]
        completed = [e for e in mine if e["event_type"] != "started"]
        agents.append(AgentStatus(
            agent=agent, status=agent_status, runs=runs,
            last_task=last["task"] if last else None,
            last_duration_ms=completed[-1]["duration_ms"] if completed else None,
        ))
    events = [AgentEvent(**e) for e in all_events if e["id"] > after_id]
    return AgentActivity(workflow_id=workflow_id, current_agent=record.get("current_agent"),
                         agents=agents, events=events,
                         reviewer_feedback=state.get("reviewer_feedback", []))


@router.get("/{workflow_id}/research")
def get_research(workflow_id: str, container: Container = Depends(get_container)) -> dict[str, Any]:
    _, state = _load(container, workflow_id)
    return {"workflow_id": workflow_id, "research_tasks": state.get("research_tasks", []),
            "research_results": state.get("research_results")}


@router.get("/{workflow_id}/analysis")
def get_analysis(workflow_id: str, container: Container = Depends(get_container)) -> dict[str, Any]:
    _, state = _load(container, workflow_id)
    return {"workflow_id": workflow_id, "uploaded_file": _public_file_meta(state.get("uploaded_file_metadata")),
            "analysis_results": state.get("analysis_results")}


def _public_file_meta(meta: dict[str, Any] | None) -> dict[str, Any] | None:
    if not meta:
        return None
    return {k: v for k, v in meta.items() if k != "stored_path"}  # don't leak server paths


@router.get("/{workflow_id}/report", response_model=ReportResponse)
def get_report(workflow_id: str, container: Container = Depends(get_container)) -> ReportResponse:
    _, state = _load(container, workflow_id)
    return ReportResponse(
        workflow_id=workflow_id, draft=state.get("writer_draft"), draft_version=state.get("draft_version", 0),
        final_report=state.get("final_report"), approval_status=state.get("approval_status"),
        reviewer_feedback=state.get("reviewer_feedback", []), human_feedback=state.get("human_feedback", []),
    )


@router.get("/{workflow_id}/report/download")
def download_report(workflow_id: str, format: str = Query(default="md", pattern="^(md|pdf)$"),
                    container: Container = Depends(get_container)) -> Response:
    record, state = _load(container, workflow_id)
    report = state.get("final_report") or state.get("writer_draft")
    if not report:
        raise HTTPException(status_code=404, detail="No report is available yet.")
    meta = state.get("execution_metadata", {})
    info = {"workflow_id": workflow_id, "status": "final" if state.get("final_report") else "draft (not approved)",
            "llm": f"{meta.get('llm', {}).get('provider')}/{meta.get('llm', {}).get('model')}",
            "search": meta.get("search_provider")}
    filename = f"agenthive_report_{workflow_id}"
    if format == "md":
        return Response(build_markdown(report, info), media_type="text/markdown",
                        headers={"Content-Disposition": f'attachment; filename="{filename}.md"'})
    chart_dir = container.settings.artifact_dir / workflow_id / "charts"
    charts = [chart_dir / c["image"] for c in (state.get("analysis_results") or {}).get("charts", []) if c.get("image")]
    pdf = build_pdf(report, info, charts)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{filename}.pdf"'})


@router.get("/{workflow_id}/charts/{name}")
def get_chart(workflow_id: str, name: str, container: Container = Depends(get_container)) -> FileResponse:
    _load(container, workflow_id)
    if not _CHART_NAME.match(name):
        raise HTTPException(status_code=400, detail="Invalid chart name.")
    path: Path = container.settings.artifact_dir / workflow_id / "charts" / name
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Chart not found.")
    return FileResponse(path, media_type="image/png")
