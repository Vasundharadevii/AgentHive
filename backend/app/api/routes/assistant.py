"""Assistant API: chat, tasks, approvals, cancel, live events (SSE), memory, health."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from fastapi import APIRouter, Depends, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.assistant_graph.runtime import AssistantRuntime
from app.assistant_graph.service import TaskError
from app.security.redact import redact

router = APIRouter(prefix="/assistant", tags=["assistant"])
ALLOWED_UPLOADS = {".pdf", ".docx", ".xlsx", ".xlsm", ".csv", ".txt", ".md", ".json", ".png", ".jpg"}
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def rt(request: Request) -> AssistantRuntime:
    a = getattr(request.app.state, "assistant", None)
    if a is None:
        raise HTTPException(503, "Assistant runtime is not available.")
    return a


def require_ui_header(x_agenthive: str | None = Header(default=None)) -> None:
    """State-changing calls need a custom header. Browsers force a CORS preflight for it, so web pages
    (including ones the browser agent visits) cannot approve actions or start tasks cross-origin."""
    if x_agenthive != "1":
        raise HTTPException(403, "Missing X-AgentHive header.")


class ChatIn(BaseModel):
    message: str = Field(min_length=3, max_length=4000)
    conversation_id: str | None = None
    attachments: list[str] = []


class DecisionIn(BaseModel):
    decision: str
    note: str = ""


class PrefIn(BaseModel):
    value: str = Field(max_length=500)


def _err(exc: TaskError):
    raise HTTPException(exc.status_code, str(exc))


@router.get("/health")
def health(a: AssistantRuntime = Depends(rt)):
    from app.assistant_graph.agents import available_agents
    llm = a.llm
    check = llm.check() if hasattr(llm, "check") else {"ok": True, "reason": None, "installed": []}
    servers = sorted({t.server for t in a.manager.list_tools()})
    return {"llm": {"provider": llm.provider, "model": llm.model, **check}, "servers": servers,
            "server_errors": a.manager.errors, "agents": sorted(available_agents(set(servers))),
            "tools": len(a.manager.list_tools()), "sandbox": [str(p) for p in a.settings.sandbox_root_list],
            "warning": ("Small local models (<7B) are unreliable at multi-step tool use."
                        if any(x in llm.model for x in (":3b", ":1b", ":0.5b", ":1.5b")) else None)}


@router.get("/tools")
def tools(a: AssistantRuntime = Depends(rt)):
    from app.security.policy import classify
    return [{"name": t.qualified, "description": t.description, "schema": t.schema,
             "default_policy": classify(t.qualified, {}).verdict.value} for t in a.manager.list_tools()]


@router.post("/upload", dependencies=[Depends(require_ui_header)])
async def upload(file: UploadFile = File(...), a: AssistantRuntime = Depends(rt)):
    name = _SAFE.sub("_", Path(file.filename or "file").name)[:100]
    if Path(name).suffix.lower() not in ALLOWED_UPLOADS:
        raise HTTPException(415, f"Unsupported file type. Allowed: {sorted(ALLOWED_UPLOADS)}")
    data = await file.read(a.settings.max_upload_mb * 1024 * 1024 + 1)
    if not data or len(data) > a.settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(413 if data else 400, "File is empty or too large.")
    dest = a.settings.sandbox_root_list[0] / "uploads"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / name).write_bytes(data)
    return {"path": f"uploads/{name}", "size": len(data)}


@router.post("/chat", dependencies=[Depends(require_ui_header)], status_code=202)
def chat(body: ChatIn, a: AssistantRuntime = Depends(rt)):
    msg = body.message.strip()
    cid = a.memory.ensure_conversation(body.conversation_id, msg)
    ctx = a.memory.context_for_prompt(cid)
    request_text = msg + (("\nAttached files (inside the workspace): " + ", ".join(body.attachments))
                          if body.attachments else "")
    try:
        tid = a.tasks.start(request_text, memory=ctx)
    except TaskError as exc:
        _err(exc)
    a.memory.add_message(cid, "user", msg, tid)
    return {"conversation_id": cid, "task_id": tid}


@router.get("/conversations")
def conversations(a: AssistantRuntime = Depends(rt)):
    return a.memory.conversations()


@router.get("/conversations/{cid}")
def conversation(cid: str, a: AssistantRuntime = Depends(rt)):
    return a.memory.messages(cid)


@router.get("/tasks")
def task_list(a: AssistantRuntime = Depends(rt)):
    return a.store.list_workflows(50)


@router.get("/tasks/{tid}")
def task_get(tid: str, a: AssistantRuntime = Depends(rt)):
    try:
        t = a.tasks.get(tid)
    except TaskError as exc:
        _err(exc)
    t["approvals"] = a.audit.approval_history(tid)
    t["actions"] = redact(a.audit.audit_rows(tid))
    t["events"] = a.store.list_events(tid)
    return redact(t)


@router.post("/tasks/{tid}/approval", dependencies=[Depends(require_ui_header)])
def task_decide(tid: str, body: DecisionIn, a: AssistantRuntime = Depends(rt)):
    try:
        a.tasks.decide(tid, body.decision, body.note)
    except TaskError as exc:
        _err(exc)
    return {"ok": True}


@router.post("/tasks/{tid}/cancel", dependencies=[Depends(require_ui_header)])
def task_cancel(tid: str, a: AssistantRuntime = Depends(rt)):
    try:
        a.tasks.cancel(tid)
    except TaskError as exc:
        _err(exc)
    return {"ok": True}


@router.post("/tasks/{tid}/resume", dependencies=[Depends(require_ui_header)])
def task_resume(tid: str, a: AssistantRuntime = Depends(rt)):
    try:
        a.tasks.resume(tid)
    except TaskError as exc:
        _err(exc)
    return {"ok": True}


@router.get("/tasks/{tid}/stream")
async def task_stream(tid: str, request: Request, a: AssistantRuntime = Depends(rt)):
    """Server-sent events: new task events as they happen, plus status changes."""
    try:
        a.tasks._require(tid)
    except TaskError as exc:
        _err(exc)

    async def gen():
        last, last_status = 0, None
        while not await request.is_disconnected():
            for ev in a.store.list_events(tid, after_id=last):
                last = ev["id"]
                yield f"event: step\ndata: {json.dumps(redact(ev), default=str)}\n\n"
            rec = a.store.get_workflow(tid)
            if rec["status"] != last_status:
                last_status = rec["status"]
                yield f"event: status\ndata: {json.dumps({'status': last_status})}\n\n"
            if last_status in ("completed", "failed", "partial", "cancelled", "rejected", "awaiting_approval") \
                    and not (a.tasks._threads.get(tid) and a.tasks._threads[tid].is_alive()):
                yield f"event: done\ndata: {json.dumps({'status': last_status})}\n\n"
                if last_status != "awaiting_approval":
                    return
            await asyncio.sleep(0.5)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.get("/preferences")
def prefs(a: AssistantRuntime = Depends(rt)):
    return a.memory.preferences()


@router.put("/preferences/{key}", dependencies=[Depends(require_ui_header)])
def pref_set(key: str, body: PrefIn, a: AssistantRuntime = Depends(rt)):
    a.memory.set_preference(key, body.value)
    return a.memory.preferences()


@router.delete("/preferences/{key}", dependencies=[Depends(require_ui_header)])
def pref_del(key: str, a: AssistantRuntime = Depends(rt)):
    a.memory.delete_preference(key)
    return a.memory.preferences()
