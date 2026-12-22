"""Logging setup with a filter that redacts anything resembling an API key."""

from __future__ import annotations

import logging
import re

_SECRET_PATTERNS = [
    re.compile(r"gsk_[A-Za-z0-9]{10,}"),          # Groq
    re.compile(r"tvly-[A-Za-z0-9-]{10,}"),        # Tavily
    re.compile(r"(sk|pk)-lf-[A-Za-z0-9-]{8,}"),   # Langfuse
    re.compile(r"(?i)(api[_-]?key|secret|token)(['\"]?\s*[:=]\s*['\"]?)[^\s'\",]+"),
]


class RedactSecretsFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = message
        for pattern in _SECRET_PATTERNS:
            redacted = pattern.sub(
                lambda m: (m.group(1) + m.group(2) + "***") if m.lastindex and m.lastindex >= 2 else "***",
                redacted,
            )
        if redacted != message:
            record.msg, record.args = redacted, None
        return True


def configure_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    if getattr(root, "_agenthive_configured", False):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    handler.addFilter(RedactSecretsFilter())
    root.handlers = [handler]
    root.setLevel(level.upper())
    for noisy in ("httpx", "httpcore", "urllib3", "matplotlib", "PIL", "fontTools"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._agenthive_configured = True  # type: ignore[attr-defined]
