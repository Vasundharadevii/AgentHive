"""Secret redaction for logs, audit records and tool output."""

from __future__ import annotations

import re
from typing import Any

PATTERNS = [
    re.compile(r"gsk_[A-Za-z0-9]{10,}"),
    re.compile(r"tvly-[A-Za-z0-9-]{10,}"),
    re.compile(r"(sk|pk)-(lf-)?[A-Za-z0-9_-]{16,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"),  # JWT
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
]
_KV = re.compile(r"(?i)((?:api[_-]?key|secret|token|password|passwd|pwd|card[_-]?number|cvv)['\"]?\s*[:=]\s*['\"]?)[^\s'\",}]+")
_SENSITIVE_KEYS = re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key|cvv|card|otp|pin)")


def redact_text(text: str) -> str:
    for p in PATTERNS:
        text = p.sub("***", text)
    return _KV.sub(lambda m: m.group(1) + "***", text)


def redact(value: Any) -> Any:
    """Recursively redact strings; values under sensitive-looking keys are fully masked."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: ("***" if isinstance(k, str) and _SENSITIVE_KEYS.search(k) else redact(v))
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value
