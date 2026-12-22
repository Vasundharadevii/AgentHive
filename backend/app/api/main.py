"""FastAPI application factory."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import __version__
from app.api.routes import assistant as assistant_routes
from app.api.routes import health, workflows
from app.config import Settings, get_settings
from app.logging_config import configure_logging
from app.services.container import Container, build_container

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None, container: Container | None = None,
               assistant=None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.container = container or build_container(settings)
        deps = app.state.container.deps
        logger.info("AgentHive API ready | llm=%s/%s | search=%s | langfuse=%s",
                    deps.llm.provider, deps.llm.model, deps.search.provider, deps.observability.enabled)
        app.state.assistant = assistant
        if assistant is None and container is None:
            from app.assistant_graph.runtime import build_runtime
            app.state.assistant = build_runtime(settings, deps.llm)
        a = app.state.assistant
        if a is not None:
            def done(tid, status, answer):
                cid = a.memory.conversation_for_task(tid)
                if cid:
                    a.memory.add_message(cid, "assistant", f"[{status}] {answer}", tid)
            a.tasks.on_finish = done
        yield
        if app.state.assistant is not None and assistant is None:
            app.state.assistant.close()
        deps.observability.flush()

    app = FastAPI(title="AgentHive API", version=__version__,
                  description="Supervisor-led multi-agent research & analysis platform.",
                  lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["*"],
    )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{"field": ".".join(str(p) for p in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": "Invalid request", "errors": errors})

    @app.exception_handler(Exception)
    async def unhandled_handler(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled API error")
        return JSONResponse(status_code=500, content={"detail": "Internal server error."})

    app.include_router(health.router, prefix="/api")
    app.include_router(workflows.router, prefix="/api")
    app.include_router(assistant_routes.router, prefix="/api")

    from app.config import PROJECT_ROOT
    dist = PROJECT_ROOT / "frontend-react" / "dist"
    if dist.exists():  # serve the built React UI from the same origin
        from fastapi.staticfiles import StaticFiles
        app.mount("/", StaticFiles(directory=str(dist), html=True), name="ui")
    return app


app = create_app()
