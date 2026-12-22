from __future__ import annotations

from fastapi import APIRouter, Depends

from app import __version__
from app.api.dependencies import get_container
from app.schemas.api import HealthResponse
from app.services.container import Container

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthResponse)
def health(container: Container = Depends(get_container)) -> HealthResponse:
    deps = container.deps
    settings = container.settings
    missing = []
    if not settings.groq_api_key:
        missing.append("GROQ_API_KEY")
    if not settings.tavily_api_key:
        missing.append("TAVILY_API_KEY")
    if not settings.langfuse_enabled:
        missing.append("LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY (optional)")
    return HealthResponse(
        status="ok",
        version=__version__,
        llm_provider=deps.llm.provider,
        llm_model=deps.llm.model,
        llm_mock=deps.llm.is_mock,
        search_provider=deps.search.provider,
        search_mock=deps.search.is_mock,
        demo_mode=deps.llm.is_mock or deps.search.is_mock,
        langfuse_enabled=deps.observability.enabled,
        observability_message=deps.observability.status_message,
        missing_keys=missing,
    )
