"""Builds the application's long-lived dependencies once."""

from __future__ import annotations

from dataclasses import dataclass

from app.agents.base import AgentDependencies
from app.config import Settings
from app.db.checkpoints import build_checkpointer
from app.db.workflow_store import WorkflowStore
from app.services.llm import build_llm_service
from app.services.observability import Observability
from app.services.workflow_service import WorkflowService
from app.tools.web_search import build_search_service


@dataclass
class Container:
    settings: Settings
    deps: AgentDependencies
    workflows: WorkflowService


def build_container(settings: Settings) -> Container:
    settings.ensure_dirs()
    observability = Observability(settings)
    deps = AgentDependencies(
        settings=settings,
        llm=build_llm_service(settings, observability),
        search=build_search_service(settings),
        store=WorkflowStore(settings.app_db_path),
        observability=observability,
    )
    workflows = WorkflowService(deps, build_checkpointer(settings.checkpoint_db_path))
    return Container(settings=settings, deps=deps, workflows=workflows)
