import pytest

from app.mcp_layer.servers import desktop


class W:
    def __init__(self, h):
        self.handle = h


def test_find_ignores_windows_not_launched_by_assistant(monkeypatch):
    monkeypatch.setattr(desktop, "_windows", lambda: [(W(1), "private - Notepad"), (W(2), "mine - Notepad")])
    monkeypatch.setattr(desktop, "_owned_handles", {2})
    w, title = desktop._find("notepad")
    assert w.handle == 2 and title == "mine - Notepad"
    monkeypatch.setattr(desktop, "_owned_handles", set())
    with pytest.raises(PermissionError, match="launched"):
        desktop._find("notepad")
