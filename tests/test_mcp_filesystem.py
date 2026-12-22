import pytest

from app.mcp_layer.manager import MCPManager, ServerConfig, ToolError
from app.mcp_layer.sandbox import SandboxError, resolve_in_sandbox


@pytest.fixture(scope="module")
def mgr(tmp_path_factory):
    root = tmp_path_factory.mktemp("sandbox")
    m = MCPManager([ServerConfig("fs", args=["-m", "app.mcp_layer.servers.filesystem"],
                                 env={"AGENTHIVE_SANDBOX_ROOTS": str(root), "PYTHONPATH": "backend"}),
                    ServerConfig("broken", command="definitely-not-a-command")]).start()
    m.root = root
    yield m
    m.stop()


def test_discovery_and_isolated_server_failure(mgr):
    names = {t.qualified for t in mgr.list_tools()}
    assert {"fs.list_dir", "fs.read_text", "fs.write_text", "fs.delete_path"} <= names
    assert "broken" in mgr.errors
    assert all(t.description and t.schema for t in mgr.list_tools())


def test_real_write_read_roundtrip(mgr):
    mgr.call("fs.write_text", {"path": "a.txt", "content": "hello"})
    assert (mgr.root / "a.txt").read_text() == "hello"
    assert mgr.call("fs.read_text", {"path": "a.txt"}) == "hello"


def test_overwrite_protection(mgr):
    mgr.call("fs.write_text", {"path": "b.txt", "content": "1"})
    with pytest.raises(ToolError):
        mgr.call("fs.write_text", {"path": "b.txt", "content": "2"})
    assert (mgr.root / "b.txt").read_text() == "1"


def test_argument_validation(mgr):
    with pytest.raises(ToolError, match="Invalid arguments"):
        mgr.call("fs.write_text", {"path": "c.txt"})
    with pytest.raises(ToolError, match="Unknown tool"):
        mgr.call("fs.nope", {})


@pytest.mark.parametrize("p", ["../escape.txt", "..\\..\\x", "C:\\Windows\\win.ini", "a\x00b"])
def test_sandbox_blocks_escape(mgr, p):
    with pytest.raises((ToolError, SandboxError)):
        mgr.call("fs.read_text", {"path": p})


def test_sandbox_unit(tmp_path):
    assert resolve_in_sandbox("x/y.txt", [tmp_path]) == tmp_path / "x" / "y.txt"
    with pytest.raises(SandboxError):
        resolve_in_sandbox("..", [tmp_path])
