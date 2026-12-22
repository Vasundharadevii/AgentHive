"""Filesystem sandbox: every path must resolve inside an allowed root."""

from __future__ import annotations

import os
from pathlib import Path


class SandboxError(PermissionError):
    pass


def roots_from_env() -> list[Path]:
    raw = os.environ.get("AGENTHIVE_SANDBOX_ROOTS", "")
    return [Path(p).resolve() for p in raw.split(os.pathsep) if p.strip()]


def resolve_in_sandbox(path: str, roots: list[Path]) -> Path:
    """Resolve `path` (following symlinks/..) and require it to sit under a root."""
    if not roots:
        raise SandboxError("No sandbox roots configured.")
    if "\x00" in path:
        raise SandboxError("Invalid path.")
    p = Path(path)
    if not p.is_absolute():
        p = roots[0] / p
    resolved = p.resolve()
    for root in roots:
        if resolved == root or root in resolved.parents:
            return resolved
    raise SandboxError(f"Path is outside the allowed folders: {path}")


def surface_errors(fn):
    """Expose the real error message to the MCP client (the SDK masks unexpected exceptions)."""
    import functools

    from mcp.server.mcpserver.exceptions import ToolError

    @functools.wraps(fn)
    def wrapper(*a, **k):
        try:
            return fn(*a, **k)
        except ToolError:
            raise
        except Exception as exc:
            raise ToolError(f"{type(exc).__name__}: {exc}"[:1500]) from None

    return wrapper
