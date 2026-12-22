"""Desktop MCP server (Windows, pywinauto/UIA). Deliberately narrow:

- launch_app only starts apps on an allowlist (optionally opening a path inside the sandbox).
- Input tools (type/hotkey/close) only work on windows belonging to processes THIS server launched.
- list_windows / read_window are read-only. There is no raw-coordinate clicking and no shell access.
"""

from __future__ import annotations

import os
import shutil
import subprocess

from mcp.server.mcpserver import MCPServer

from app.mcp_layer.sandbox import resolve_in_sandbox, roots_from_env, surface_errors

mcp = MCPServer("desktop")
_launched: dict[int, str] = {}   # pid -> app name
_owned_handles: set[int] = set()  # windows that appeared because of launch_app

APPS = {
    "vscode": lambda: shutil.which("code") or shutil.which("code.cmd"),
    "notepad": lambda: shutil.which("notepad.exe"),
    "calculator": lambda: shutil.which("calc.exe"),
    "chrome": lambda: next((p for p in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                                         r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe")
                            if os.path.exists(p)), None),
    "explorer": lambda: shutil.which("explorer.exe"),
}


def _desktop():
    from pywinauto import Desktop
    return Desktop(backend="uia")


def _windows():
    out = []
    for w in _desktop().windows():
        try:
            title = w.window_text()
            if title.strip():
                out.append((w, title))
        except Exception:
            continue
    return out


def _owned(w) -> bool:
    try:
        return w.handle in _owned_handles
    except Exception:
        return False


def _find(title_contains: str):
    """Only windows the assistant launched are visible to read/type/close tools (privacy + safety)."""
    matches = [(w, t) for w, t in _windows() if _owned(w) and title_contains.lower() in t.lower()]
    if not matches:
        raise PermissionError(f"No assistant-launched window with title containing '{title_contains}'. "
                              "Only windows opened via launch_app can be read or controlled.")
    return matches[0]


@mcp.tool()
@surface_errors
def list_apps() -> list[str]:
    """List application names that can be launched, and whether each is installed."""
    return [f"{n}: {'available' if f() else 'not installed'}" for n, f in APPS.items()]


@mcp.tool()
@surface_errors
def launch_app(app: str, path: str = "") -> str:
    """Launch an allowlisted application (vscode, notepad, calculator, chrome, explorer), optionally opening
    a file/folder inside the allowed folders."""
    if app not in APPS:
        raise PermissionError(f"'{app}' is not on the application allowlist: {sorted(APPS)}")
    exe = APPS[app]()
    if not exe:
        raise FileNotFoundError(f"{app} is not installed or not on PATH.")
    args = [exe]
    if path:
        args.append(str(resolve_in_sandbox(path, roots_from_env())))
    before = {w.handle for w, _ in _windows()}
    proc = subprocess.Popen(args, shell=exe.lower().endswith(".cmd"), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _launched[proc.pid] = app
    import time
    new = []
    for _ in range(20):                       # wait up to ~10 s for a NEW window to appear
        time.sleep(0.5)
        new = [(w, t) for w, t in _windows() if w.handle not in before]
        if new:
            break
    for w, _t in new:
        _owned_handles.add(w.handle)
    if not new:
        return (f"started {app} (pid {proc.pid}) but NO new window was detected "
                "(it may have reused an existing window or failed to open).")
    return f"started {app}; new window(s): " + ", ".join(repr(t[:60]) for _, t in new)


@mcp.tool()
@surface_errors
def list_windows() -> list[dict]:
    """List visible top-level window titles (read-only)."""
    return [{"title": t[:120], "controlled_by_agent": _owned(w)} for w, t in _windows()][:40]


@mcp.tool()
@surface_errors
def type_into_window(title_contains: str, text: str) -> str:
    """Type text into a window that this assistant launched."""
    w, t = _find(title_contains)
    if not _owned(w):
        raise PermissionError("That window was not launched by the assistant; input is refused.")
    w.set_focus()
    from pywinauto.keyboard import send_keys
    send_keys(text.replace("{", "{{}").replace("}", "{}}").replace(" ", "{SPACE}").replace("\n", "{ENTER}"),
              pause=0.01)
    return f"typed {len(text)} characters into '{t}'"


@mcp.tool()
@surface_errors
def read_window(title_contains: str) -> str:
    """Read the visible text of a window's edit/document controls (read-only)."""
    w, t = _find(title_contains)
    texts = []
    for c in w.descendants():
        try:
            if c.element_info.control_type in ("Edit", "Document", "Text"):
                v = c.window_text() or (c.get_value() if hasattr(c, "get_value") else "")
                if v and v.strip():
                    texts.append(v.strip())
        except Exception:
            continue
    return f"[{t}]\n" + "\n".join(dict.fromkeys(texts))[:4000]


@mcp.tool()
@surface_errors
def close_window(title_contains: str) -> str:
    """Close a window that this assistant launched (it will not force-discard unsaved work)."""
    w, t = _find(title_contains)
    if not _owned(w):
        raise PermissionError("That window was not launched by the assistant; refusing to close it.")
    w.close()
    return f"asked '{t}' to close"


if __name__ == "__main__":
    mcp.run("stdio")
