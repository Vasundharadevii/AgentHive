"""Sandboxed filesystem MCP server (stdio). Roots come from AGENTHIVE_SANDBOX_ROOTS."""

from __future__ import annotations

import shutil

from mcp.server.mcpserver import MCPServer

from app.mcp_layer.sandbox import resolve_in_sandbox, surface_errors, roots_from_env

mcp = MCPServer("filesystem")
MAX_READ = 200_000


def _p(path: str):
    return resolve_in_sandbox(path, roots_from_env())


@mcp.tool()
@surface_errors
def list_dir(path: str = ".") -> list[dict]:
    """List files and folders in a directory."""
    d = _p(path)
    return [{"name": e.name, "is_dir": e.is_dir(), "size": e.stat().st_size if e.is_file() else None}
            for e in sorted(d.iterdir())][:500]


@mcp.tool()
@surface_errors
def read_text(path: str) -> str:
    """Read a UTF-8 text file (truncated at 200k characters)."""
    return _p(path).read_text(encoding="utf-8", errors="replace")[:MAX_READ]


@mcp.tool()
@surface_errors
def write_text(path: str, content: str, overwrite: bool = False) -> str:
    """Create a text file. Fails if it exists unless overwrite=true."""
    p = _p(path)
    if p.exists() and not overwrite:
        raise FileExistsError(f"{p.name} already exists; pass overwrite=true.")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
    return f"wrote {len(content)} chars to {p}"


@mcp.tool()
@surface_errors
def move_path(source: str, destination: str) -> str:
    """Move or rename a file or folder."""
    s, d = _p(source), _p(destination)
    if d.exists():
        raise FileExistsError(f"{d.name} already exists.")
    d.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(s), str(d))
    return f"moved {s} -> {d}"


@mcp.tool()
@surface_errors
def delete_path(path: str) -> str:
    """Delete a file or folder (irreversible)."""
    p = _p(path)
    shutil.rmtree(p) if p.is_dir() else p.unlink()
    return f"deleted {p}"


if __name__ == "__main__":
    mcp.run("stdio")
