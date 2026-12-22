"""Web search tool (Tavily) with bounded retries and a clearly-labelled mock."""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from hashlib import sha1

from pydantic import BaseModel

from app.config import ServiceMode, Settings

logger = logging.getLogger(__name__)


class SearchError(RuntimeError):
    pass


class SearchResult(BaseModel):
    title: str
    url: str
    content: str
    score: float | None = None
    published_date: str | None = None
    query: str


class SearchService(ABC):
    provider = "abstract"
    is_mock = False

    @abstractmethod
    def search(self, query: str) -> list[SearchResult]: ...


class TavilySearchService(SearchService):
    provider = "tavily"

    def __init__(self, settings: Settings) -> None:
        from tavily import TavilyClient

        if not settings.tavily_api_key:
            raise SearchError("TAVILY_API_KEY is not configured.")
        self._client = TavilyClient(api_key=settings.tavily_api_key.get_secret_value())
        self._max_results = settings.tavily_max_results
        self._attempts = settings.search_max_retries + 1

    def search(self, query: str) -> list[SearchResult]:
        last_exc: Exception | None = None
        for attempt in range(1, self._attempts + 1):
            try:
                response = self._client.search(
                    query=query,
                    max_results=self._max_results,
                    search_depth="advanced",
                    include_answer=False,
                )
                results = [
                    SearchResult(
                        title=(item.get("title") or "Untitled").strip(),
                        url=item["url"],
                        content=(item.get("content") or "").strip(),
                        score=item.get("score"),
                        published_date=item.get("published_date"),
                        query=query,
                    )
                    for item in response.get("results", [])
                    if item.get("url")
                ]
                logger.info("Tavily query ok results=%d attempt=%d", len(results), attempt)
                return results
            except Exception as exc:
                last_exc = exc
                logger.warning("Tavily query failed attempt=%d error=%s", attempt, type(exc).__name__)
                if attempt < self._attempts:
                    time.sleep(min(2 ** attempt, 8))
        raise SearchError(f"Tavily search failed after {self._attempts} attempts: {type(last_exc).__name__}")


class MockSearchService(SearchService):
    """DEMO MODE ONLY. Returns placeholder results that are explicitly labelled as such."""

    provider = "mock"
    is_mock = True

    def search(self, query: str) -> list[SearchResult]:
        slug = sha1(query.encode()).hexdigest()[:8]
        return [
            SearchResult(
                title=f"[DEMO SOURCE {i}] Placeholder result for '{query}'",
                url=f"https://example.com/agenthive-demo/{slug}/{i}",
                content=(
                    f"Demo placeholder {i} for the query '{query}', standing in for a real web article. "
                    "Configure TAVILY_API_KEY to replace this with live web research."
                ),
                score=round(0.9 - i * 0.1, 2),
                query=query,
            )
            for i in range(1, 3)
        ]


def build_search_service(settings: Settings) -> SearchService:
    if settings.effective_search_mode == ServiceMode.LIVE:
        return TavilySearchService(settings)
    logger.warning("TAVILY_API_KEY not set: using DEMO (mock) web search.")
    return MockSearchService()
