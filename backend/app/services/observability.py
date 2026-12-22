"""Optional Langfuse observability.

If Langfuse credentials are not configured, every method becomes a no-op and
`enabled` is False, so the application runs unchanged.
"""

from __future__ import annotations

import logging
from contextlib import contextmanager, nullcontext
from typing import Any, Iterator

from app.config import Settings

logger = logging.getLogger(__name__)


class _NullSpan:
    def update(self, **_: Any) -> None:  # pragma: no cover - trivial
        return None


class Observability:
    def __init__(self, settings: Settings) -> None:
        self.enabled = False
        self.status_message = "Langfuse disabled: LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY not set."
        self._client: Any = None
        if not settings.langfuse_enabled:
            logger.info(self.status_message)
            return
        try:
            from langfuse import Langfuse

            self._client = Langfuse(
                public_key=settings.langfuse_public_key.get_secret_value(),  # type: ignore[union-attr]
                secret_key=settings.langfuse_secret_key.get_secret_value(),  # type: ignore[union-attr]
                host=settings.langfuse_host,
            )
            self.enabled = True
            self.status_message = f"Langfuse enabled ({settings.langfuse_host})."
            logger.info(self.status_message)
        except Exception as exc:  # never let observability crash the app
            self.status_message = f"Langfuse disabled: initialisation failed ({type(exc).__name__})."
            logger.warning(self.status_message)

    # ------------------------------------------------------------------ ids
    def trace_id_for(self, workflow_id: str) -> str | None:
        """Deterministic trace id so every run/resume of a workflow lands in one trace."""
        if not self.enabled:
            return None
        return self._client.create_trace_id(seed=workflow_id)

    # ------------------------------------------------------------------ spans
    @contextmanager
    def workflow_trace(self, workflow_id: str, name: str, input: Any = None) -> Iterator[Any]:
        if not self.enabled:
            yield _NullSpan()
            return
        from langfuse import propagate_attributes

        with propagate_attributes(
            session_id=workflow_id,
            trace_name="agenthive.workflow",
            tags=["agenthive"],
            metadata={"workflow_id": workflow_id},
        ):
            with self._client.start_as_current_observation(
                trace_context={"trace_id": self.trace_id_for(workflow_id)},
                name=name,
                as_type="chain",
                input=input,
            ) as span:
                yield span

    @contextmanager
    def agent_span(
        self, workflow_id: str, agent: str, input: Any = None, as_type: str = "agent"
    ) -> Iterator[Any]:
        if not self.enabled:
            yield _NullSpan()
            return
        try:
            cm = self._client.start_as_current_observation(
                trace_context={"trace_id": self.trace_id_for(workflow_id)},
                name=f"agent.{agent}",
                as_type=as_type,
                input=input,
                metadata={"agent": agent, "workflow_id": workflow_id},
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Langfuse span failed: %s", type(exc).__name__)
            cm = nullcontext(_NullSpan())
        with cm as span:
            yield span

    @contextmanager
    def tool_span(self, workflow_id: str, name: str, input: Any = None) -> Iterator[Any]:
        with self.agent_span(workflow_id, name, input=input, as_type="tool") as span:
            yield span

    def langchain_callbacks(self) -> list[Any]:
        """Callback handler that records LLM calls (model, tokens, latency) under the current span."""
        if not self.enabled:
            return []
        try:
            from langfuse.langchain import CallbackHandler

            return [CallbackHandler()]
        except Exception:  # pragma: no cover
            return []

    def flush(self) -> None:
        if self.enabled:
            try:
                self._client.flush()
            except Exception:  # pragma: no cover
                logger.warning("Langfuse flush failed")
