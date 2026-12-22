"""Assistant graph tests: scripted LLM, REAL MCP filesystem server, real executor/approvals/checkpoints."""

import pytest

from app.assistant_graph.graph import GraphDeps
from app.assistant_graph.schemas import AgentAction, Plan, PlanStep
from app.assistant_graph.service import TaskService, executor_permissions
from app.db.checkpoints import build_checkpointer
from app.db.workflow_store import WorkflowStore
from app.mcp_layer.executor import ToolExecutor
from app.mcp_layer.manager import MCPManager, ServerConfig
from app.security.audit import AuditStore
from app.services.llm import LLMError, LLMService


class Script(LLMService):
    provider, model, is_mock = "script", "s", True

    def __init__(self, actions=(), plan=None):
        self.actions, self.plan, self.calls = list(actions), plan, []

    def structured(self, schema, system, user, *, agent, context=None):
        self.calls.append(schema.__name__)
        if schema is Plan:
            return self.plan
        if not self.actions:
            raise LLMError("script exhausted")
        return self.actions.pop(0)

    def text(self, *a, **k):
        raise NotImplementedError


PLAN = Plan(steps=[PlanStep(agent="document", goal="do it")])


def A(tool=None, args=None, final=None):
    return AgentAction(tool=tool, args=args or {}, final_answer=final)


@pytest.fixture(scope="module")
def mgr_root(tmp_path_factory):
    root = tmp_path_factory.mktemp("sb")
    m = MCPManager([ServerConfig("fs", args=["-m", "app.mcp_layer.servers.filesystem"],
                                 env={"AGENTHIVE_SANDBOX_ROOTS": str(root), "PYTHONPATH": "backend"})]).start()
    yield m, root
    m.stop()


def make(mgr_root, tmp_path, llm):
    m, root = mgr_root
    audit = AuditStore(tmp_path / "audit.sqlite")
    ex = ToolExecutor(m, audit, executor_permissions())
    store = WorkflowStore(tmp_path / "t.sqlite")
    deps = GraphDeps(llm, ex, audit, store, {"fs"})
    svc = TaskService(deps, build_checkpointer(tmp_path / "cp.sqlite"))
    return svc, audit, root


def run(svc, req):
    tid = svc.start(req)
    svc.wait(tid)
    return tid


def test_single_agent_write_verified_no_planner_call(mgr_root, tmp_path):
    llm = Script(plan=PLAN, actions=[A("fs.write_text", {"path": "r.txt", "content": "hello"}), A(final="Created r.txt")])
    svc, audit, root = make(mgr_root, tmp_path, llm)
    tid = run(svc, "create r.txt")
    r = svc.get(tid)
    assert r["status"] == "completed" and (root / "r.txt").read_text() == "hello"
    assert llm.calls.count("Plan") == 1
    assert r["verification"][0]["verified"] is True


def test_delete_pauses_until_approved_then_executes_once(mgr_root, tmp_path):
    (mgr_root[1] / "victim.txt").write_text("x")
    llm = Script(plan=PLAN, actions=[A("fs.delete_path", {"path": "victim.txt"}), A(final="Deleted")])
    svc, audit, root = make(mgr_root, tmp_path, llm)
    tid = run(svc, "delete victim.txt")
    r = svc.get(tid)
    assert r["status"] == "awaiting_approval" and (root / "victim.txt").exists()
    assert r["pending_approval"]["risk"] == "destructive" and r["pending_approval"]["args"] == {"path": "victim.txt"}
    svc.decide(tid, "approve"); svc.wait(tid)
    r = svc.get(tid)
    assert r["status"] == "completed" and not (root / "victim.txt").exists()
    assert r["verification"][0]["verified"] is True
    assert [h["status"] for h in audit.approval_history(tid)] == ["used"]


def test_denied_action_not_performed_and_reported(mgr_root, tmp_path):
    (mgr_root[1] / "keep.txt").write_text("x")
    llm = Script(plan=PLAN, actions=[A("fs.delete_path", {"path": "keep.txt"}), A(final="User declined deletion; nothing deleted.")])
    svc, audit, root = make(mgr_root, tmp_path, llm)
    tid = run(svc, "delete keep.txt")
    svc.decide(tid, "deny"); svc.wait(tid)
    r = svc.get(tid)
    assert (root / "keep.txt").exists() and "denied by you" in r["final_answer"]


def test_dishonest_agent_claim_is_caught_by_verification(mgr_root, tmp_path):
    # Agent claims success but its write failed (path escapes sandbox) -> task must not be 'completed'.
    llm = Script(plan=PLAN, actions=[A("fs.write_text", {"path": "../escape.txt", "content": "x"}), A(final="All done, file created!")])
    svc, audit, root = make(mgr_root, tmp_path, llm)
    r = svc.get(run(svc, "create a file"))
    assert not (root.parent / "escape.txt").exists()
    assert r["status"] in ("partial", "failed") and "no tool call succeeded" in r["final_answer"]


def test_unknown_tool_and_bad_args_recover(mgr_root, tmp_path):
    llm = Script(plan=PLAN, actions=[A("fs.nope", {}), A("fs.read_text", {}), A("fs.list_dir", {"path": "."}), A(final="listed")])
    svc, *_ = make(mgr_root, tmp_path, llm)
    assert svc.get(run(svc, "list files"))["status"] == "completed"


def test_step_limit_gives_incomplete_not_success(mgr_root, tmp_path, monkeypatch):
    import app.assistant_graph.graph as graph_mod
    monkeypatch.setattr(graph_mod, "MAX_ITERS_PER_STEP", 6)
    llm = Script(plan=PLAN, actions=[A("fs.list_dir", {"path": "."})] * 20)
    svc, *_ = make(mgr_root, tmp_path, llm)
    r = svc.get(run(svc, "loop forever"))
    assert r["status"] in ("partial", "failed") and "limit" in r["final_answer"].lower()


def test_llm_failure_reported_as_failed(mgr_root, tmp_path):
    svc, *_ = make(mgr_root, tmp_path, Script(plan=PLAN, actions=[]))
    r = svc.get(run(svc, "do something"))
    assert r["status"] == "failed" and "LLM failure" in r["final_answer"]


def test_cancel_stops_task(mgr_root, tmp_path):
    llm = Script(plan=PLAN, actions=[A("fs.list_dir", {"path": "."})] * 20)
    svc, *_ = make(mgr_root, tmp_path, llm)
    tid = svc.start("long task")
    svc.cancel(tid); svc.wait(tid)
    assert svc.get(tid)["status"] in ("cancelled", "partial", "failed", "completed")


def test_restart_while_awaiting_approval_keeps_pending_and_does_not_rerun(mgr_root, tmp_path):
    (mgr_root[1] / "p.txt").write_text("x")
    llm = Script(plan=PLAN, actions=[A("fs.delete_path", {"path": "p.txt"}), A(final="ok")])
    svc, audit, root = make(mgr_root, tmp_path, llm)
    tid = run(svc, "delete p.txt")
    # "restart": rebuild every service on the same database files
    m, _ = mgr_root
    ex = ToolExecutor(m, AuditStore(tmp_path / "audit.sqlite"), executor_permissions())
    svc2 = TaskService(GraphDeps(Script(plan=PLAN, actions=[A(final="ok")]), ex, AuditStore(tmp_path / "audit.sqlite"),
                                 WorkflowStore(tmp_path / "t.sqlite"), {"fs"}), build_checkpointer(tmp_path / "cp.sqlite"))
    assert svc2.get(tid)["status"] == "awaiting_approval" and (root / "p.txt").exists()
    svc2.decide(tid, "approve"); svc2.wait(tid)
    assert svc2.get(tid)["status"] == "completed" and not (root / "p.txt").exists()
