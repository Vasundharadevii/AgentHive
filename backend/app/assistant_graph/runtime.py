"""Builds the assistant runtime: MCP servers, policy executor, audit, memory and task service."""

from __future__ import annotations

import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path

from app.assistant_graph import agents as agents_mod
from app.assistant_graph.graph import GraphDeps
from app.assistant_graph.service import TaskService, executor_permissions
from app.config import Settings
from app.db.checkpoints import build_checkpointer
from app.db.workflow_store import WorkflowStore
from app.mcp_layer.executor import ToolExecutor
from app.mcp_layer.manager import MCPManager, ServerConfig
from app.memory import MemoryStore
from app.security.audit import AuditStore
from app.services.llm import LLMService

logger = logging.getLogger(__name__)
BUILTIN = {n: f"app.mcp_layer.servers.{m}" for n, m in
           [("fs", "filesystem"), ("documents", "documents"), ("terminal", "terminal"),
            ("web", "web"), ("browser", "browser"), ("desktop", "desktop")]}


@dataclass
class AssistantRuntime:
    settings: Settings
    llm: LLMService
    manager: MCPManager
    audit: AuditStore
    memory: MemoryStore
    store: WorkflowStore
    tasks: TaskService

    def close(self) -> None:
        self.manager.stop()


def load_extra_servers(path: Path) -> list[dict]:
    """mcp_servers.json: [{"name","command","args","env","agents":[...]}]. Lets users add tools without code."""
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return [d for d in data if isinstance(d, dict) and d.get("name") and d.get("command")]


def build_runtime(settings: Settings, llm: LLMService) -> AssistantRuntime:
    settings.ensure_dirs()
    env = {"AGENTHIVE_SANDBOX_ROOTS": ";".join(str(p) for p in settings.sandbox_root_list).replace(";", __import__("os").pathsep),
           "PYTHONPATH": str(Path(__file__).resolve().parents[2]),
           "AGENTHIVE_HEADLESS": "1" if settings.headless_browser else "0",
           "AGENTHIVE_BROWSER_PROFILE": str(settings.data_dir / "browser_profile"),
           "TAVILY_API_KEY": settings.tavily_api_key.get_secret_value() if settings.tavily_api_key else ""}
    import os
    os.environ["AGENTHIVE_SANDBOX_ROOTS"] = env["AGENTHIVE_SANDBOX_ROOTS"]  # policy checks run in this process too
    enabled = {s.strip() for s in settings.enabled_servers.split(",") if s.strip()}
    configs = [ServerConfig(n, args=["-m", mod], env=env) for n, mod in BUILTIN.items() if n in enabled]
    for extra in load_extra_servers(settings.mcp_servers_file):
        configs.append(ServerConfig(extra["name"], command=extra["command"], args=extra.get("args", []),
                                    env={**env, **extra.get("env", {})}))
        agents_mod.attach_server(extra["name"], extra.get("agents", []))
    manager = MCPManager(configs, call_timeout=settings.mcp_call_timeout_seconds).start()
    for name, err in manager.errors.items():
        logger.error("MCP server '%s' unavailable: %s", name, err)
    audit = AuditStore(settings.audit_db_path)
    executor = ToolExecutor(manager, audit, executor_permissions())
    store = WorkflowStore(settings.tasks_db_path)
    server_names = {t.server for t in manager.list_tools()}
    deps = GraphDeps(llm, executor, audit, store, server_names)
    tasks = TaskService(deps, build_checkpointer(settings.task_checkpoint_db_path),
                        timeout_s=settings.workflow_timeout_seconds)
    return AssistantRuntime(settings, llm, manager, audit, MemoryStore(settings.memory_db_path), store, tasks)
