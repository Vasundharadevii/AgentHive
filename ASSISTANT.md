# AgentHive Universal Assistant (local-first)

A supervisor-led multi-agent assistant that plans a task, uses real tools through MCP, asks before risky
actions, and verifies results. The original research/report workflow is unchanged and still available.

## Run

```powershell
.\scripts\setup.ps1            # once: venv + requirements
.\.venv\Scripts\python -m playwright --version   # Playwright uses your installed Chrome; no download
.\scripts\start_assistant.ps1  # checks Ollama/model, builds the UI, serves everything on :8000
```
Open http://127.0.0.1:8000. Default model `qwen2.5:7b` (override with `OLLAMA_MODEL`, e.g. `qwen2.5:3b`).
Agents may only touch `workspace\` unless you set `SANDBOX_ROOTS=C:\path1;C:\path2` in `.env`.

## How it works
`plan (Supervisor) -> step (agent loop over MCP tools) <-> approval (interrupt) -> verify -> finalize`

| Agent | Tools (MCP servers) |
|---|---|
| document | `fs`, `documents` (PDF/DOCX/XLSX/CSV/TXT read; DOCX/XLSX/CSV write), `desktop` |
| coding | `fs`, `terminal`, `desktop` (open VS Code) |
| browser / research / travel | `browser` (Playwright + real Chrome), `web` (search, fetch) |
| desktop | `desktop` (allowlisted apps; acts only on windows it launched) |
| verification | read-only re-checks of what was written/deleted/moved/created |

Add tools without code changes: list extra MCP servers in `mcp_servers.json`
(`[{"name":"x","command":"python","args":["server.py"],"agents":["research"]}]`). Unknown tools are
**approval-required by default**.

## Safety model (enforced in code, not by prompts)
- Every tool call passes `ToolExecutor` -> policy gate. Deletes, overwrites, shell chaining, non-allowlisted
  commands, purchases/submits/sends, sensitive form fields and app launches need explicit approval.
- Approvals are bound to the exact tool+arguments, single-use, and only the API can grant them.
- Irreversible actions are recorded in a ledger: after a crash/restart they are **never repeated**.
- Sandboxed paths, blocked command patterns, private-network URL blocking, secret redaction in logs/audit,
  untrusted-content isolation and injection scanning, per-step/time limits, full audit log (`data/audit.sqlite`).

## Tests
```powershell
.\.venv\Scripts\python -m pytest                    # mocked/unit + real MCP subprocess tests
.\.venv\Scripts\python -m pytest -m integration     # real Chrome and real Notepad on this machine
```

## Honest limitations
- **CPU speed:** on 8 GB RAM / no usable GPU, a 7B model takes minutes per LLM call; a simple task took ~3+ min.
  Smaller models are faster but unreliable at multi-step tool use.
- **Booking:** the Travel agent searches/compares and prepares details; there is no local booking API, so
  completing a purchase through a website is attempted only via the browser and always stops for approval.
- **Browser** uses a fresh isolated Chrome profile: it is not signed in to your accounts.
- **Desktop control** is deliberately narrow (allowlisted apps, assistant-launched windows, keyboard text).
  No arbitrary clicking by coordinates. Windows only.
- Web search uses DuckDuckGo's HTML endpoint (no key); it can break if the page format changes or block bots.
- Verification is deterministic for files/documents/app launch. For web interactions the page snapshot is the
  evidence; the assistant cannot prove a remote booking succeeded beyond what the page shows.
