"""Deterministic verification of mutating tool calls. Evidence comes from re-reading real state."""

from __future__ import annotations

from typing import Callable

from app.mcp_layer.executor import ToolExecutor

Verifier = Callable[[ToolExecutor, str, dict], tuple[bool, str]]


def _read(ex: ToolExecutor, wf: str, path: str, key: str) -> tuple[bool, str]:
    out = ex.execute(wf, "verification", "fs.read_text", {"path": path}, step_key=f"verify:{key}")
    return out.ok, out.output


def verify_write(ex, wf, args, key="") -> tuple[bool, str]:
    ok, text = _read(ex, wf, args["path"], key)
    if not ok:
        return False, f"file not readable after write: {text[:120]}"
    expected = args.get("content", "")
    return (text == expected[: len(text)] and len(text) == min(len(expected), 200_000),
            f"file exists, {len(text)} chars")


def verify_delete(ex, wf, args, key="") -> tuple[bool, str]:
    ok, _ = _read(ex, wf, args["path"], key)
    return (not ok, "path no longer exists" if not ok else "path still exists")


def verify_move(ex, wf, args, key="") -> tuple[bool, str]:
    ok, _ = _read(ex, wf, args["destination"], key)
    out = ex.execute(wf, "verification", "fs.list_dir", {"path": args["destination"]}, step_key=f"verify:{key}:d")
    return (ok or out.ok, "destination exists" if (ok or out.ok) else "destination missing")


def verify_document(ex, wf, args, key="") -> tuple[bool, str]:
    out = ex.execute(wf, "verification", "documents.read_document", {"path": args["path"], "max_chars": 2000},
                     step_key=f"verify:{key}")
    return out.ok and bool(out.output.strip()), ("file readable and non-empty" if out.ok else out.output[:120])


def verify_launch(ex, wf, args, key="") -> tuple[bool, str]:
    import time
    keywords = {"vscode": "visual studio code", "notepad": "notepad", "calculator": "calculator",
                "chrome": "chrome", "explorer": ""}
    kw = keywords.get(args.get("app", ""), args.get("app", "")).lower()
    for n in range(6):                      # windows can take a few seconds to appear
        out = ex.execute(wf, "verification", "desktop.list_windows", {}, step_key=f"verify:{key}:{n}")
        if out.ok and (kw in out.output.lower() if kw else bool(out.output.strip("[] \n"))):
            return True, f"window matching '{kw or 'any'}' is visible"
        time.sleep(1.5)
    return False, "no matching window appeared"


# Tools whose own returned output is the evidence (page snapshot, exit code): not flagged as unverified.
SELF_EVIDENT = {"browser.click", "browser.type_text", "browser.press_key", "browser.take_screenshot",
                "browser.upload_file", "browser.select_option", "browser.ask_user", "browser.compose_email",
                "terminal.run_command"}

VERIFIERS: dict[str, Verifier] = {
    "desktop.launch_app": verify_launch,
    "documents.create_docx": verify_document, "documents.create_xlsx": verify_document,
    "documents.create_csv": verify_document, "documents.append_xlsx_row": verify_document,
    "fs.write_text": verify_write, "fs.delete_path": verify_delete, "fs.move_path": verify_move,
}


def register_verifier(tool: str, fn: Verifier) -> None:
    VERIFIERS[tool] = fn
