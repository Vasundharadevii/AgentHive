"""Terminal MCP server: bounded command execution inside the sandbox.

Defense in depth: the policy gate decides approval in the executor; this server independently
refuses blocked commands, pins cwd to the sandbox, scrubs secrets from the environment,
applies a timeout and caps output.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess

from mcp.server.mcpserver import MCPServer

from app.mcp_layer.sandbox import resolve_in_sandbox, surface_errors, roots_from_env
from app.security.policy import Verdict, classify_command
from app.security.redact import redact_text

mcp = MCPServer("terminal")
_BUILTINS = {"dir", "echo", "type", "cd", "mkdir", "where"}
_SECRET_ENV = re.compile(r"(?i)(key|token|secret|password|passwd|credential)")


@mcp.tool()
@surface_errors
def run_command(command: str, cwd: str = ".", timeout_seconds: int = 60) -> str:
    """Run a command in a sandbox folder. Returns exit code, stdout and stderr (truncated)."""
    if classify_command(command).verdict == Verdict.DENY:
        raise PermissionError("Command blocked by safety policy.")
    workdir = resolve_in_sandbox(cwd, roots_from_env())
    env = {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}
    first = command.split()[0].lower()
    use_shell = first in _BUILTINS and os.name == "nt"
    # Windows: pass the string to CreateProcess (no shell, correct quoting); POSIX: argv list.
    argv = command if os.name == "nt" else shlex.split(command)
    try:
        r = subprocess.run(argv, cwd=workdir, env=env, shell=use_shell,
                           capture_output=True, text=True, timeout=min(max(timeout_seconds, 1), 300),
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise TimeoutError(f"Command exceeded {timeout_seconds}s and was killed.")
    out = redact_text(f"exit_code={r.returncode}\n--stdout--\n{r.stdout[-6000:]}\n--stderr--\n{r.stderr[-3000:]}")
    if r.returncode != 0:
        raise RuntimeError(out)
    return out


if __name__ == "__main__":
    mcp.run("stdio")
