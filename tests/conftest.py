"""Shared fixtures. All LLM and search calls are mocked: the suite costs no API credits."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Callable

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agents.base import AgentDependencies  # noqa: E402
from app.config import ServiceMode, Settings  # noqa: E402
from app.db.checkpoints import build_checkpointer  # noqa: E402
from app.db.workflow_store import WorkflowStore  # noqa: E402
from app.services.demo_llm import DemoLLMService  # noqa: E402
from app.services.observability import Observability  # noqa: E402
from app.services.workflow_service import WorkflowService  # noqa: E402
from app.tools.web_search import SearchError, SearchResult, SearchService  # noqa: E402

SAMPLE_CSV = ROOT / "sample_data" / "ai_industry_2020_2025.csv"
COMBINED_REQUEST = ("Research the latest developments in the AI industry, analyze the uploaded dataset, "
                    "identify important trends and prepare a professional business report.")
RESEARCH_REQUEST = "Research the latest developments in generative AI regulation and write a briefing."
DATA_REQUEST = "Analyze the uploaded dataset and summarise the main statistics for leadership."


class ScriptedLLM(DemoLLMService):
    """Demo LLM whose responses can be overridden per schema / for text, with call recording."""

    provider = "scripted"
    model = "scripted-test"

    def __init__(self) -> None:
        self.structured_overrides: dict[type, Callable[[dict], Any]] = {}
        self.text_override: Callable[[dict, int], str] | None = None
        self.calls: list[tuple[str, str]] = []
        self.text_calls = 0
        self.last_user_prompt: dict[str, str] = {}

    def structured(self, schema, system, user, *, agent, context=None):
        self.calls.append((agent, schema.__name__))
        self.last_user_prompt[schema.__name__] = user
        if schema in self.structured_overrides:
            return self.structured_overrides[schema](context or {})
        return super().structured(schema, system, user, agent=agent, context=context)

    def text(self, system, user, *, agent, context=None):
        self.calls.append((agent, "text"))
        self.text_calls += 1
        self.last_user_prompt["text"] = user
        if self.text_override:
            return self.text_override(context or {}, self.text_calls)
        return super().text(system, user, agent=agent, context=context)


class FakeSearch(SearchService):
    provider = "fake"
    is_mock = True

    def __init__(self, fail: bool = False, empty: bool = False) -> None:
        self.fail = fail
        self.empty = empty
        self.queries: list[str] = []

    def search(self, query: str) -> list[SearchResult]:
        self.queries.append(query)
        if self.fail:
            raise SearchError("simulated Tavily outage")
        if self.empty:
            return []
        n = len(self.queries)
        return [
            SearchResult(title=f"Article {n}-{i}", url=f"https://news.test/{n}/{i}",
                         content=f"Company {n}{i} announced a new model in 2026. Further details follow.",
                         score=0.9 - i / 10, query=query)
            for i in range(2)
        ]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        groq_api_key=None, tavily_api_key=None,
        langfuse_public_key=None, langfuse_secret_key=None,
        llm_mode=ServiceMode.MOCK, search_mode=ServiceMode.MOCK,
        max_review_attempts=3, max_human_revisions=3,
    )


@pytest.fixture
def llm() -> ScriptedLLM:
    return ScriptedLLM()


@pytest.fixture
def search() -> FakeSearch:
    return FakeSearch()


def build_service(settings: Settings, llm, search) -> WorkflowService:
    settings.ensure_dirs()
    deps = AgentDependencies(settings=settings, llm=llm, search=search,
                             store=WorkflowStore(settings.app_db_path), observability=Observability(settings))
    return WorkflowService(deps, build_checkpointer(settings.checkpoint_db_path))


@pytest.fixture
def service(settings, llm, search) -> WorkflowService:
    return build_service(settings, llm, search)


@pytest.fixture
def deps(settings, llm, search) -> AgentDependencies:
    settings.ensure_dirs()
    return AgentDependencies(settings=settings, llm=llm, search=search,
                             store=WorkflowStore(settings.app_db_path), observability=Observability(settings))


def sample_upload() -> tuple[str, bytes]:
    return ("ai_industry.csv", SAMPLE_CSV.read_bytes())


def run_to_pause(service: WorkflowService, request: str, upload=None, timeout: float = 60) -> str:
    workflow_id = service.start(request, upload)
    service.wait(workflow_id, timeout)
    return workflow_id


def events_for(service: WorkflowService, workflow_id: str, agent: str, event_type: str = "started") -> list[dict]:
    return [e for e in service.store.list_events(workflow_id) if e["agent"] == agent and e["event_type"] == event_type]
