"""REAL desktop test: launches Notepad on this machine. Run: pytest -m integration"""
import time

import pytest

from app.assistant_graph.service import executor_permissions
from app.mcp_layer.executor import ApprovalRequired, ToolExecutor
from app.mcp_layer.manager import MCPManager, ServerConfig, ToolError
from app.security.audit import AuditStore
from app.assistant_graph.verify import verify_launch

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def ex(tmp_path_factory):
    d = tmp_path_factory.mktemp("d")
    m = MCPManager([ServerConfig("desktop", args=["-m", "app.mcp_layer.servers.desktop"],
                                 env={"AGENTHIVE_SANDBOX_ROOTS": str(d), "PYTHONPATH": "backend"})]).start()
    assert not m.errors, m.errors
    yield ToolExecutor(m, AuditStore(d / "a.sqlite"), executor_permissions()), m
    m.stop()


def test_launch_needs_approval_then_opens_real_window(ex):
    e, m = ex
    with pytest.raises(ApprovalRequired) as r:
        e.execute("w", "desktop", "desktop.launch_app", {"app": "notepad"}, step_key="1")
    e._audit.decide(r.value.approval_id, True)
    out = e.execute("w", "desktop", "desktop.launch_app", {"app": "notepad"}, step_key="1", approval_id=r.value.approval_id)
    assert out.ok
    if "NO new window" in out.output:
        # Windows 11 Notepad reused the user's existing tabbed window: control must be refused, not taken.
        with pytest.raises(ToolError, match="launched"):
            m.call("desktop.type_into_window", {"title_contains": "Notepad", "text": "x"})
        ok, _ = verify_launch(e, "w", {"app": "notepad"}, key="1")  # verifier may still see a Notepad window
        return
    ok, evidence = verify_launch(e, "w", {"app": "notepad"}, key="1")
    assert ok, evidence
    time.sleep(1)
    m.call("desktop.type_into_window", {"title_contains": "Notepad", "text": "hello from agent"})
    assert "hello from agent" in m.call("desktop.read_window", {"title_contains": "Notepad"})
    m.call("desktop.close_window", {"title_contains": "Notepad"})


def test_non_allowlisted_app_and_foreign_windows_refused(ex):
    e, m = ex
    with pytest.raises(ToolError, match="allowlist"):
        m.call("desktop.launch_app", {"app": "powershell"})
    with pytest.raises(ToolError):
        m.call("desktop.type_into_window", {"title_contains": "Program Manager", "text": "x"})

