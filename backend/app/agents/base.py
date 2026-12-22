"""Common agent plumbing: dependencies, event logging, tracing and failure capture."""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from langchain_core.runnables import RunnableConfig

from app.config import Settings
from app.db.workflow_store import WorkflowStore
from app.services.llm import LLMService
from app.services.observability import Observability
from app.state import AgentHiveState
from app.tools.web_search import SearchService

logger = logging.getLogger(__name__)


@dataclass
class AgentDependencies:
    settings: Settings
    llm: LLMService
    search: SearchService
    store: WorkflowStore
    observability: Observability


def error_entry(agent: str, message: str, recoverable: bool = True) -> dict[str, Any]:
    return {
        "agent": agent,
        "message": message[:500],
        "recoverable": recoverable,
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


class BaseAgent(ABC):
    """A LangGraph node. Subclasses implement `run` and return a partial state update."""

    name: str = "agent"

    def __init__(self, deps: AgentDependencies) -> None:
        self.deps = deps

    @abstractmethod
    def run(self, state: AgentHiveState, config: RunnableConfig) -> dict[str, Any]: ...

    def describe_task(self, state: AgentHiveState) -> str:
        return self.name

    def summarize(self, update: dict[str, Any]) -> dict[str, Any]:
        return {}

    def on_failure(self, state: AgentHiveState, exc: Exception) -> dict[str, Any]:
        return {}

    def __call__(self, state: AgentHiveState, config: RunnableConfig) -> dict[str, Any]:
        workflow_id = state["conversation_id"]
        task = self.describe_task(state)
        store = self.deps.store
        store.add_event(workflow_id, self.name, "started", task)
        store.update_workflow(workflow_id, current_agent=self.name)
        started = time.perf_counter()
        with self.deps.observability.agent_span(workflow_id, self.name, input={"task": task}) as span:
            try:
                update = self.run(state, config)
            except Exception as exc:
                duration = int((time.perf_counter() - started) * 1000)
                message = f"{type(exc).__name__}: {exc}"
                logger.exception("Agent %s failed in workflow %s", self.name, workflow_id)
                store.add_event(workflow_id, self.name, "failed", task, {"error": message[:500]}, duration)
                span.update(level="ERROR", status_message=message[:500])
                update = self.on_failure(state, exc)
                update.setdefault("errors", [error_entry(self.name, message)])
                update["current_agent"] = self.name
                return update
            duration = int((time.perf_counter() - started) * 1000)
            summary = self.summarize(update)
            store.add_event(workflow_id, self.name, "completed", task, summary, duration)
            span.update(output=summary, metadata={"duration_ms": duration})
        update["current_agent"] = self.name
        update["execution_metadata"] = {
            **update.get("execution_metadata", {}),
            f"last_{self.name}_ms": duration,
        }
        return update
