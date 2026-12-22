import sys

import pytest

from app.mcp_layer.manager import MCPManager, ServerConfig, ToolError


@pytest.fixture(scope="module")
def m(tmp_path_factory):
    root = tmp_path_factory.mktemp("sb")
    env = {"AGENTHIVE_SANDBOX_ROOTS": str(root), "PYTHONPATH": "backend"}
    mgr = MCPManager([ServerConfig("documents", args=["-m", "app.mcp_layer.servers.documents"], env=env),
                      ServerConfig("terminal", args=["-m", "app.mcp_layer.servers.terminal"], env=env)]).start()
    mgr.root = root
    yield mgr
    mgr.stop()


def test_docx_xlsx_csv_roundtrip(m):
    m.call("documents.create_docx", {"path": "r.docx", "title": "Report", "paragraphs": ["# Intro", "Hello world"]})
    assert "Hello world" in m.call("documents.read_document", {"path": "r.docx"})
    m.call("documents.create_xlsx", {"path": "d.xlsx", "rows": [["a", "b"], [1, 2]]})
    assert "1 | 2" in m.call("documents.read_document", {"path": "d.xlsx"})
    m.call("documents.create_csv", {"path": "d.csv", "rows": [["x", "y"], [3, 4]]})
    assert "3,4" in m.call("documents.read_document", {"path": "d.csv"})


def test_pdf_read(m):
    from fpdf import FPDF
    pdf = FPDF(); pdf.add_page(); pdf.set_font("helvetica", size=12); pdf.cell(text="Quarterly revenue 42")
    pdf.output(str(m.root / "q.pdf"))
    assert "Quarterly revenue 42" in m.call("documents.read_document", {"path": "q.pdf"})


def test_document_sandbox_and_overwrite(m):
    with pytest.raises(ToolError):
        m.call("documents.read_document", {"path": "../../etc/passwd.txt"})
    with pytest.raises(ToolError):
        m.call("documents.create_csv", {"path": "d.csv", "rows": [["z"]]})
    with pytest.raises(ToolError):
        m.call("documents.read_document", {"path": "d.exe"})


def test_terminal_runs_real_command(m):
    out = m.call("terminal.run_command", {"command": f'python -c "print(6*7)"'})
    assert "exit_code=0" in out and "42" in out


def test_terminal_blocks_dangerous_and_escapes(m):
    with pytest.raises(ToolError, match="blocked"):
        m.call("terminal.run_command", {"command": "rm -rf /"})
    with pytest.raises(ToolError):
        m.call("terminal.run_command", {"command": "dir", "cwd": ".."})


def test_terminal_timeout_and_failure(m):
    with pytest.raises(ToolError):
        m.call("terminal.run_command", {"command": 'python -c "import time;time.sleep(10)"', "timeout_seconds": 1})
    with pytest.raises(ToolError, match="exit_code=1"):
        m.call("terminal.run_command", {"command": 'python -c "raise SystemExit(1)"'})


def test_secrets_not_in_terminal_env(m, monkeypatch):
    out = m.call("terminal.run_command", {"command": 'python -c "import os;print(sorted(k for k in os.environ if \'KEY\' in k.upper()))"'})
    assert "[]" in out
