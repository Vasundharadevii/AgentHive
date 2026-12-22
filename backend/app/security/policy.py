"""Policy gate: classifies every tool call. Pure code, never delegated to an LLM."""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from enum import Enum
from typing import Any


class Risk(str, Enum):
    READ = "read"
    WRITE = "write"
    DESTRUCTIVE = "destructive"
    EXTERNAL = "external"      # sends/purchases/submits: affects the outside world
    BLOCKED = "blocked"


class Verdict(str, Enum):
    ALLOW = "allow"
    APPROVE = "approve"        # needs explicit human approval
    DENY = "deny"


@dataclass
class Decision:
    verdict: Verdict
    risk: Risk
    reason: str


# tool name (after the server prefix) -> risk. Unknown tools default to WRITE-with-approval (fail closed).
TOOL_RISK: dict[str, Risk] = {
    "list_dir": Risk.READ, "read_text": Risk.READ, "write_text": Risk.WRITE, "move_path": Risk.WRITE,
    "delete_path": Risk.DESTRUCTIVE,
    "read_document": Risk.READ, "create_docx": Risk.WRITE, "create_xlsx": Risk.WRITE, "create_csv": Risk.WRITE,
    "search_web": Risk.READ, "fetch_page": Risk.READ,
    "open_url": Risk.READ, "page_snapshot": Risk.READ, "go_back": Risk.READ, "wait_for_text": Risk.READ,
    "take_screenshot": Risk.WRITE, "select_option": Risk.WRITE, "compose_email": Risk.WRITE, "scroll": Risk.READ,
    "append_xlsx_row": Risk.WRITE, "close_browser": Risk.READ, "press_key": Risk.WRITE,
}
_RISKY_UI = re.compile(r"(?i)\b(buy|purchase|pay|place order|book( now)?|confirm( booking| purchase| order)?|checkout|"
                       r"check out|submit|send|delete|remove account|subscribe|donate|transfer|sign contract|complete)\b")
_SENSITIVE_FIELD = re.compile(r"(?i)(card|cvv|cvc|expiry|password|passwd|otp|pin\b|ssn|aadhaar|passport|iban|account.?number)")
_READ_PREFIXES = ("list_", "read_", "get_", "search_", "find_", "extract_", "screenshot", "snapshot", "navigate",
                  "wait_", "describe_")
_EXTERNAL_WORDS = ("send", "purchase", "buy", "book", "pay", "submit", "checkout", "post_", "upload", "publish")
_DESTRUCTIVE_WORDS = ("delete", "remove", "drop", "wipe", "format", "kill", "uninstall")

# Terminal policy -------------------------------------------------------------------------
SAFE_COMMANDS = {"dir", "ls", "cat", "type", "echo", "pwd", "cd", "git", "python", "pytest", "pip", "node", "npm",
                 "npx", "where", "which", "tree", "head", "tail", "findstr", "grep", "mkdir"}
READONLY_GIT = {"status", "log", "diff", "show", "branch", "rev-parse", "ls-files"}
BLOCKED_PATTERNS = [
    r"\brm\s+(-\w*\s+)*-?\w*r\w*f?\s+(/|~|\*|[A-Za-z]:)", r"\bformat\s+[a-z]:", r"\bdel\s+/[sfq]", r"\brmdir\s+/s",
    r"\bshutdown\b", r"\breg\s+(add|delete)", r"\bdiskpart\b", r"\bmkfs\b", r"\bdd\s+if=", r":\(\)\s*\{",
    r"\bcurl\b[^|]*\|\s*(sh|bash|powershell|iex)", r"\biex\b|\binvoke-expression\b", r"\bnet\s+user\b",
    r"\bgit\s+push\s+.*--force", r"\bgit\s+reset\s+--hard", r"-enc(odedcommand)?\b",
]
_SHELL_META = re.compile(r"[;&|`$><]|\$\(")


def classify_command(cmd: str) -> Decision:
    low = cmd.strip().lower()
    if not low:
        return Decision(Verdict.DENY, Risk.BLOCKED, "Empty command.")
    for p in BLOCKED_PATTERNS:
        if re.search(p, low):
            return Decision(Verdict.DENY, Risk.BLOCKED, "Command matches a blocked pattern.")
    try:
        parts = shlex.split(low, posix=False)
    except ValueError:
        return Decision(Verdict.DENY, Risk.BLOCKED, "Unparseable command.")
    exe = parts[0].removesuffix(".exe")
    if _SHELL_META.search(low):
        return Decision(Verdict.APPROVE, Risk.DESTRUCTIVE, "Command uses shell chaining/redirection.")
    if exe not in SAFE_COMMANDS:
        return Decision(Verdict.APPROVE, Risk.DESTRUCTIVE, f"'{exe}' is not on the command allowlist.")
    if exe == "git" and (len(parts) < 2 or parts[1] not in READONLY_GIT):
        return Decision(Verdict.APPROVE, Risk.WRITE, "git command that may change the repository.")
    if exe in {"pip", "npm", "npx"}:
        return Decision(Verdict.APPROVE, Risk.WRITE, "Package installation/execution.")
    if exe in {"python", "node", "pytest", "mkdir"}:
        return Decision(Verdict.APPROVE if exe == "mkdir" else Verdict.ALLOW,
                        Risk.WRITE, "Runs project code/tests inside the workspace.")
    return Decision(Verdict.ALLOW, Risk.READ, "Read-only allowlisted command.")


def _target_exists(args: dict[str, Any]) -> bool:
    """True if the file the call would overwrite exists. Unknown/unresolvable -> assume it does (fail closed)."""
    from app.mcp_layer.sandbox import SandboxError, resolve_in_sandbox, roots_from_env
    path = args.get("path") or args.get("destination")
    if not isinstance(path, str):
        return True
    try:
        return resolve_in_sandbox(path, roots_from_env()).exists()
    except SandboxError:
        return True  # escapes are rejected by the sandbox itself; keep asking until then
    except Exception:
        return True


def classify(tool: str, args: dict[str, Any]) -> Decision:
    """`tool` is 'server.name'."""
    server, _, name = tool.partition(".")
    if server == "terminal" and name == "run_command":
        return classify_command(str(args.get("command", "")))
    if server == "desktop":
        if name in ("list_apps", "list_windows", "read_window"):
            return Decision(Verdict.ALLOW, Risk.READ, "Read-only desktop inspection.")
        if name == "launch_app":
            return Decision(Verdict.APPROVE, Risk.WRITE, "Starts a desktop application.")
        if name == "type_into_window":
            return Decision(Verdict.ALLOW, Risk.WRITE, "Typing into an assistant-launched window.")
        return Decision(Verdict.APPROVE, Risk.WRITE, "Closes a window (unsaved work may be affected).")
    if server == "browser" and name == "click":
        if _RISKY_UI.search(str(args.get("target", ""))):
            return Decision(Verdict.APPROVE, Risk.EXTERNAL, "Click looks like a purchase/submit/send/delete action.")
        return Decision(Verdict.ALLOW, Risk.WRITE, "Page interaction.")
    if server == "browser" and name == "type_text":
        if _SENSITIVE_FIELD.search(str(args.get("selector", ""))):
            return Decision(Verdict.APPROVE, Risk.EXTERNAL, "Entering sensitive personal/payment data.")
        return Decision(Verdict.ALLOW, Risk.WRITE, "Typing into a page field.")
    if server == "browser" and name == "ask_user":
        return Decision(Verdict.APPROVE, Risk.WRITE, "Needs you to act in the browser window (log in, CAPTCHA, "
                        "check details). Do it, then press Approve to continue.")
    if server == "browser" and name == "upload_file":
        return Decision(Verdict.APPROVE, Risk.EXTERNAL, "Uploads a local file to the website.")
    if server == "browser" and name == "open_url" and not re.match(r"(?i)^https?://", str(args.get("url", ""))):
        return Decision(Verdict.DENY, Risk.BLOCKED, "Only http(s) URLs may be opened.")
    risk = TOOL_RISK.get(name)
    if risk is None:
        low = name.lower()
        if any(w in low for w in _EXTERNAL_WORDS):
            risk = Risk.EXTERNAL
        elif any(w in low for w in _DESTRUCTIVE_WORDS):
            risk = Risk.DESTRUCTIVE
        elif low.startswith(_READ_PREFIXES):
            risk = Risk.READ
        else:
            return Decision(Verdict.APPROVE, Risk.WRITE, "Unclassified tool: approval required (fail closed).")
    if risk == Risk.READ:
        return Decision(Verdict.ALLOW, risk, "Read-only.")
    if risk == Risk.WRITE:
        if args.get("overwrite") and _target_exists(args):
            return Decision(Verdict.APPROVE, risk, "Overwrites an existing file.")
        return Decision(Verdict.ALLOW, risk, "Creates new files inside the sandbox.")
    return Decision(Verdict.APPROVE, risk, "Irreversible or externally visible action.")
