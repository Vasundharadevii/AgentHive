"""LLM access layer.

`LLMService` is the single interface agents use. `GroqLLMService` calls the real
Groq API through LangChain; `DemoLLMService` (see demo_llm.py) is a clearly
labelled deterministic stand-in used only when no Groq key is configured.
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.services.observability import Observability

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    """Raised when the LLM fails after all retries. Never swallowed silently."""


class LLMService(ABC):
    provider: str = "abstract"
    model: str = "n/a"
    is_mock: bool = False

    @abstractmethod
    def structured(
        self, schema: type[T], system: str, user: str, *, agent: str, context: dict | None = None
    ) -> T:
        """Return a validated `schema` instance. `context` carries the raw inputs (used by the demo LLM)."""

    @abstractmethod
    def text(self, system: str, user: str, *, agent: str, context: dict | None = None) -> str:
        """Return free text (Markdown)."""

    def describe(self) -> dict[str, Any]:
        return {"provider": self.provider, "model": self.model, "mock": self.is_mock}


class GroqLLMService(LLMService):
    provider = "groq"

    def __init__(self, settings: Settings, observability: Observability) -> None:
        from langchain_groq import ChatGroq

        if not settings.groq_api_key:
            raise LLMError("GROQ_API_KEY is not configured.")
        self.model = settings.groq_model
        self._max_attempts = settings.llm_max_retries + 1
        self._obs = observability
        def make(model: str):
            return ChatGroq(model=model, temperature=settings.llm_temperature, api_key=settings.groq_api_key,
                            timeout=settings.llm_timeout_seconds,
                            max_retries=0)  # we own the retry loop so it is bounded and logged
        self._make = make
        self._chat = make(settings.groq_model)
        # Free-tier quotas are per model: when one is exhausted for a long time, switch to the next.
        self._fallbacks = [m.strip() for m in settings.groq_fallback_models.split(",")
                           if m.strip() and m.strip() != settings.groq_model]

    def _invoke_with_retry(self, build: Any, messages: list[tuple[str, str]], agent: str,
                           json_fallback: Any = None) -> Any:
        runnable = build(self._chat)
        import re as _re
        last_exc: Exception | None = None
        attempt, rate_waits = 0, 0
        while attempt < self._max_attempts:
            attempt += 1
            started = time.perf_counter()
            try:
                result = runnable.invoke(
                    messages,
                    config={
                        "callbacks": self._obs.langchain_callbacks(),
                        "run_name": f"{agent}.llm",
                        "metadata": {"agent": agent, "attempt": attempt},
                    },
                )
                logger.info(
                    "LLM call ok agent=%s attempt=%d latency=%.2fs",
                    agent, attempt, time.perf_counter() - started,
                )
                return result
            except ValidationError as exc:
                last_exc = exc
                logger.warning("LLM structured output invalid agent=%s attempt=%d", agent, attempt)
            except Exception as exc:  # network, rate limit, provider errors
                last_exc = exc
                if json_fallback is not None and "tool_use_failed" in str(exc):
                    # The model answered in text instead of the required tool call: ask again in JSON mode.
                    build, messages = json_fallback
                    json_fallback = None
                    runnable = build(self._chat)
                    attempt -= 1
                    logger.info("Structured output fell back to JSON mode agent=%s", agent)
                    continue
                if type(exc).__name__ == "RateLimitError" and rate_waits < 8:
                    # Free-tier limits: wait exactly as long as the provider asks; does not use up an attempt.
                    m = _re.search(r"try again in (?:(\d+)m)?([\d.]+)(ms|s)", str(exc))
                    wait = 3.0
                    if m:
                        wait = int(m.group(1) or 0) * 60 + float(m.group(2)) / (1000 if m.group(3) == "ms" else 1)
                    if wait > 45:  # quota exhausted for minutes/hours, not a short burst
                        if self._fallbacks:
                            self.model = self._fallbacks.pop(0)
                            logger.warning("Rate limit (%.0fs) on current model; switching to %s", wait, self.model)
                            self._chat = self._make(self.model)
                            runnable = build(self._chat)
                            attempt -= 1
                            continue
                        raise LLMError(f"{agent}: Groq free-tier limit reached; try again in about "
                                       f"{wait / 60:.0f} min, or set LLM_PROVIDER=ollama in .env.") from exc
                    rate_waits += 1
                    attempt -= 1
                    logger.info("Rate limited agent=%s: waiting %.1fs", agent, wait)
                    time.sleep(min(wait + 0.3, 60))
                    continue
                logger.warning(
                    "LLM call failed agent=%s attempt=%d error=%s", agent, attempt, type(exc).__name__
                )
            if attempt < self._max_attempts:
                time.sleep(min(2 ** attempt, 8))
        raise LLMError(
            f"{agent}: LLM call failed after {self._max_attempts} attempts "
            f"({type(last_exc).__name__}: {str(last_exc)[:200]})"
        )

    def structured(
        self, schema: type[T], system: str, user: str, *, agent: str, context: dict | None = None
    ) -> T:
        import json as _json
        json_system = (f"{system}\n\nReply with ONLY a JSON object matching this JSON schema:\n"
                       f"{_json.dumps(schema.model_json_schema())}")
        result = self._invoke_with_retry(
            lambda chat: chat.with_structured_output(schema), [("system", system), ("human", user)], agent,
            json_fallback=(lambda chat: chat.with_structured_output(schema, method="json_mode"),
                           [("system", json_system), ("human", user)]))
        if result is None:
            raise LLMError(f"{agent}: LLM returned no structured output.")
        return result if isinstance(result, schema) else schema.model_validate(result)

    def text(self, system: str, user: str, *, agent: str, context: dict | None = None) -> str:
        message = self._invoke_with_retry(lambda chat: chat, [("system", system), ("human", user)], agent)
        content = getattr(message, "content", "")
        if not content or not str(content).strip():
            raise LLMError(f"{agent}: LLM returned an empty response.")
        return str(content)


class OllamaLLMService(LLMService):
    """Local LLM via Ollama's HTTP API. Structured output uses JSON-schema constrained decoding."""

    provider = "ollama"

    def __init__(self, settings: Settings) -> None:
        import httpx

        self.model = settings.ollama_model
        self._base = settings.ollama_base_url.rstrip("/")
        self._attempts = settings.llm_max_retries + 1
        self._num_ctx = settings.ollama_num_ctx
        self._temp = settings.llm_temperature
        self._client = httpx.Client(timeout=httpx.Timeout(settings.ollama_timeout_seconds, connect=5.0))

    def check(self) -> dict[str, Any]:
        """Report whether Ollama is reachable and the configured model installed."""
        try:
            r = self._client.get(f"{self._base}/api/tags", timeout=5)
            r.raise_for_status()
            names = [m["name"] for m in r.json().get("models", [])]
        except Exception as exc:
            return {"ok": False, "reason": f"Ollama unreachable ({type(exc).__name__}). Run: ollama serve",
                    "installed": []}
        ok = self.model in names or f"{self.model}:latest" in names
        return {"ok": ok, "installed": names,
                "reason": None if ok else f"Model '{self.model}' not installed. Run: ollama pull {self.model}"}

    def _chat(self, system: str, user: str, agent: str, fmt: Any = None) -> str:
        body: dict[str, Any] = {
            "model": self.model, "stream": False, "keep_alive": "30m",
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": self._temp, "num_ctx": self._num_ctx},
        }
        if fmt is not None:
            body["format"] = fmt
        last_exc: Exception | None = None
        for attempt in range(1, self._attempts + 1):
            started = time.perf_counter()
            try:
                r = self._client.post(f"{self._base}/api/chat", json=body)
                r.raise_for_status()
                content = r.json().get("message", {}).get("content", "")
                if not content.strip():
                    raise LLMError("empty response")
                logger.info("Ollama call ok agent=%s attempt=%d latency=%.2fs",
                            agent, attempt, time.perf_counter() - started)
                return content
            except Exception as exc:
                last_exc = exc
                logger.warning("Ollama call failed agent=%s attempt=%d error=%s",
                               agent, attempt, type(exc).__name__)
                if attempt < self._attempts:
                    time.sleep(min(2 ** attempt, 8))
        raise LLMError(f"{agent}: Ollama call failed after {self._attempts} attempts "
                       f"({type(last_exc).__name__}: {str(last_exc)[:200]})")

    def structured(
        self, schema: type[T], system: str, user: str, *, agent: str, context: dict | None = None
    ) -> T:
        last: Exception | None = None
        for _ in range(self._attempts):
            raw = self._chat(system, user, agent, fmt=schema.model_json_schema())
            try:
                return schema.model_validate_json(raw)
            except ValidationError as exc:
                last = exc
                user = f"{user}\n\nYour previous output was invalid ({str(exc)[:200]}). Return valid JSON only."
        raise LLMError(f"{agent}: invalid structured output after retries ({str(last)[:200]})")

    def text(self, system: str, user: str, *, agent: str, context: dict | None = None) -> str:
        return self._chat(system, user, agent)


def build_llm_service(settings: Settings, observability: Observability) -> LLMService:
    from app.config import ServiceMode
    from app.services.demo_llm import DemoLLMService

    provider = settings.llm_provider
    if provider == "auto":
        provider = "groq" if settings.groq_api_key and settings.groq_api_key.get_secret_value().strip() else "ollama"
    if provider == "ollama" and settings.llm_mode != ServiceMode.MOCK:
        return OllamaLLMService(settings)
    if provider == "groq" and settings.llm_mode != ServiceMode.MOCK:
        return GroqLLMService(settings, observability)
    if settings.effective_llm_mode == ServiceMode.LIVE:
        return GroqLLMService(settings, observability)
    logger.warning("GROQ_API_KEY not set: using DEMO (mock) LLM. Outputs are template-generated.")
    return DemoLLMService()
