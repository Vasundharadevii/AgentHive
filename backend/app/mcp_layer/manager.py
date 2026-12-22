"""MCP client manager: connects to several MCP servers, discovers tools, validates and calls them.

Runs an asyncio loop in a background thread so synchronous LangGraph nodes can call tools.
Every call is argument-validated against the tool's JSON schema and bounded by a timeout.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
from dataclasses import dataclass, field
from typing import Any

import jsonschema
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

logger = logging.getLogger(__name__)


class ToolError(RuntimeError):
    """Tool missing, invalid arguments, timeout or execution failure."""


@dataclass
class ServerConfig:
    name: str
    command: str = sys.executable
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class ToolInfo:
    server: str
    name: str
    description: str
    schema: dict

    @property
    def qualified(self) -> str:
        return f"{self.server}.{self.name}"


class MCPManager:
    def __init__(self, servers: list[ServerConfig], call_timeout: float = 60.0) -> None:
        self._configs = servers
        self._timeout = call_timeout
        self._sessions: dict[str, ClientSession] = {}
        self._tools: dict[str, ToolInfo] = {}
        self.errors: dict[str, str] = {}
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True, name="mcp-loop")
        self._stop: asyncio.Event | None = None
        self._tasks: list[asyncio.Task] = []

    # ------------------------------------------------------------ lifecycle
    def start(self) -> "MCPManager":
        self._thread.start()
        self._run(self._connect_all(), 120)
        return self

    def stop(self) -> None:
        if self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)
            try:
                self._run(self._join(), 15)
            except Exception:
                logger.warning("MCP shutdown error", exc_info=True)
        self._loop.call_soon_threadsafe(self._loop.stop)

    async def _join(self) -> None:
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def _run(self, coro, timeout: float):
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return fut.result(timeout)
        except TimeoutError as exc:
            fut.cancel()
            raise ToolError(f"Timed out after {timeout:.0f}s.") from exc

    async def _connect_all(self) -> None:
        # One task per server: anyio scopes must be entered and exited in the same task.
        self._stop = asyncio.Event()
        ready = [asyncio.Event() for _ in self._configs]
        self._tasks = [asyncio.create_task(self._serve(c, r)) for c, r in zip(self._configs, ready)]
        await asyncio.gather(*(r.wait() for r in ready))

    async def _serve(self, cfg: ServerConfig, ready: asyncio.Event) -> None:
        try:
            params = StdioServerParameters(command=cfg.command, args=cfg.args, env={**os.environ, **cfg.env})
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    for t in (await session.list_tools()).tools:
                        info = ToolInfo(cfg.name, t.name, t.description or "", t.input_schema or {})
                        self._tools[info.qualified] = info
                    self._sessions[cfg.name] = session
                    ready.set()
                    await self._stop.wait()
        except BaseException as exc:  # one broken server must not take down the rest
            if cfg.name not in self._sessions:
                leaf = exc
                while getattr(leaf, "exceptions", None):
                    leaf = leaf.exceptions[0]
                self.errors[cfg.name] = f"{type(leaf).__name__}: {leaf}"[:300]
                logger.error("MCP server '%s' failed to start: %s", cfg.name, self.errors[cfg.name])
        finally:
            self._sessions.pop(cfg.name, None)
            ready.set()

    # ------------------------------------------------------------ discovery
    def list_tools(self, servers: set[str] | None = None) -> list[ToolInfo]:
        return [t for t in self._tools.values() if servers is None or t.server in servers]

    def get_tool(self, qualified: str) -> ToolInfo:
        if qualified not in self._tools:
            raise ToolError(f"Unknown tool '{qualified}'.")
        return self._tools[qualified]

    def validate(self, qualified: str, args: dict[str, Any]) -> None:
        schema = self.get_tool(qualified).schema
        try:
            jsonschema.validate(args, schema)
        except jsonschema.ValidationError as exc:
            raise ToolError(f"Invalid arguments for {qualified}: {exc.message}") from exc

    # ------------------------------------------------------------ execution
    def call(self, qualified: str, args: dict[str, Any], timeout: float | None = None) -> str:
        """Validate then execute. Returns tool text output; raises ToolError on any failure."""
        info = self.get_tool(qualified)
        self.validate(qualified, args)
        t = timeout or self._timeout
        session = self._sessions[info.server]
        result = self._run(session.call_tool(info.name, args, read_timeout_seconds=t), t + 5)
        text = "\n".join(getattr(c, "text", "") for c in result.content)
        if result.is_error:
            raise ToolError(text[:500] or "Tool reported an error.")
        return text
