import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.assistant_graph.runtime import AssistantRuntime
from app.assistant_graph.graph import GraphDeps
from app.assistant_graph.schemas import AgentAction, Plan, PlanStep
from app.assistant_graph.service import TaskService, executor_permissions
from app.config import Settings
from app.db.checkpoints import build_checkpointer
from app.db.workflow_store import WorkflowStore
from app.mcp_layer.executor import ToolExecutor
from app.mcp_layer.manager import MCPManager, ServerConfig
from app.memory import MemoryStore
from app.security.audit import AuditStore
from test_assistant_graph import PLAN, A, Script

H = {"X-AgentHive": "1"}


@pytest.fixture(scope="module")
def mgr(tmp_path_factory):
    root = tmp_path_factory.mktemp("sb")
    m = MCPManager([ServerConfig("fs", args=["-m", "app.mcp_layer.servers.filesystem"],
                                 env={"AGENTHIVE_SANDBOX_ROOTS": str(root), "PYTHONPATH": "backend"})]).start()
    m.root = root
    yield m
    m.stop()


def client(mgr, tmp_path, llm):
    s = Settings(data_dir=tmp_path, sandbox_roots=str(mgr.root))
    audit = AuditStore(tmp_path / "a.sqlite")
    store = WorkflowStore(tmp_path / "t.sqlite")
    ex = ToolExecutor(mgr, audit, executor_permissions())
    tasks = TaskService(GraphDeps(llm, ex, audit, store, {"fs"}), build_checkpointer(tmp_path / "c.sqlite"))
    rt = AssistantRuntime(s, llm, mgr, audit, MemoryStore(tmp_path / "m.sqlite"), store, tasks)
    app = create_app(s, assistant=rt)
    c = TestClient(app)
    c.__enter__()
    return c, rt


def wait(rt, tid):
    rt.tasks.wait(tid)


def test_post_requires_ui_header(mgr, tmp_path):
    c, rt = client(mgr, tmp_path, Script(plan=PLAN))
    assert c.post("/api/assistant/chat", json={"message": "hello there"}).status_code == 403
    assert c.post("/api/assistant/tasks/x/approval", json={"decision": "approve"}).status_code == 403


def test_chat_approval_flow_end_to_end(mgr, tmp_path):
    (mgr.root / "z.txt").write_text("x")
    c, rt = client(mgr, tmp_path, Script(plan=PLAN, actions=[A("fs.delete_path", {"path": "z.txt"}), A(final="Deleted z.txt")]))
    r = c.post("/api/assistant/chat", json={"message": "delete z.txt please"}, headers=H).json()
    wait(rt, r["task_id"])
    t = c.get(f"/api/assistant/tasks/{r['task_id']}").json()
    assert t["status"] == "awaiting_approval" and (mgr.root / "z.txt").exists()
    assert t["pending_approval"]["tool"] == "fs.delete_path"
    assert c.post(f"/api/assistant/tasks/{r['task_id']}/approval", json={"decision": "maybe"}, headers=H).status_code == 422
    assert c.post(f"/api/assistant/tasks/{r['task_id']}/approval", json={"decision": "approve"}, headers=H).status_code == 200
    wait(rt, r["task_id"])
    t = c.get(f"/api/assistant/tasks/{r['task_id']}").json()
    assert t["status"] == "completed" and not (mgr.root / "z.txt").exists()
    assert t["approvals"][0]["status"] == "used" and t["actions"] and t["events"]
    msgs = c.get(f"/api/assistant/conversations/{r['conversation_id']}").json()
    assert [m["role"] for m in msgs] == ["user", "assistant"]


def test_approve_when_not_waiting_is_409(mgr, tmp_path):
    c, rt = client(mgr, tmp_path, Script(plan=PLAN, actions=[A(final="hi")]))
    r = c.post("/api/assistant/chat", json={"message": "just answer"}, headers=H).json()
    wait(rt, r["task_id"])
    assert c.post(f"/api/assistant/tasks/{r['task_id']}/approval", json={"decision": "approve"}, headers=H).status_code == 409
    assert c.get("/api/assistant/tasks/nope").status_code == 404


def test_upload_validation_and_health_and_tools(mgr, tmp_path):
    c, rt = client(mgr, tmp_path, Script(plan=PLAN))
    ok = c.post("/api/assistant/upload", files={"file": ("../../r.txt", b"hi")}, headers=H)
    assert ok.status_code == 200 and ok.json()["path"] == "uploads/r.txt" and (mgr.root / "uploads" / "r.txt").exists()
    assert c.post("/api/assistant/upload", files={"file": ("x.exe", b"MZ")}, headers=H).status_code == 415
    h = c.get("/api/assistant/health").json()
    assert "fs" in h["servers"] and "document" in h["agents"]
    assert any(t["name"] == "fs.delete_path" and t["default_policy"] == "approve" for t in c.get("/api/assistant/tools").json())


def test_preferences_memory_feeds_next_task(mgr, tmp_path):
    llm = Script(plan=PLAN, actions=[A(final="ok")])
    c, rt = client(mgr, tmp_path, llm)
    assert c.put("/api/assistant/preferences/currency", json={"value": "INR"}, headers=H).json() == {"currency": "INR"}
    assert "INR" in rt.memory.context_for_prompt("none")
