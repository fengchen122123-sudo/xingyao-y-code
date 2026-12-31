"""启动预热：MCP 首次等待标记（warm_mcp_connection）回归。"""


def test_warm_mcp_connection_marks_first_wait_done(monkeypatch):
    import core.llm as llm_mod

    calls = []

    class _Mgr:
        def _ensure_connected(self):
            calls.append(1)
            return False

        def get_schemas(self):
            return []

    monkeypatch.setattr(llm_mod, "_get_mcp_manager", lambda: _Mgr())
    monkeypatch.setattr(llm_mod, "_mcp_first_wait_done", False)

    assert llm_mod.warm_mcp_connection() is False
    assert calls == [1]
    assert llm_mod._mcp_first_wait_done is True

    # 预热（即使失败）之后，get_tools_schema 不应再次等待连接
    llm_mod.get_tools_schema()
    assert calls == [1], "首次等待标记置位后不应再调用 _ensure_connected"


def test_warm_mcp_connection_swallows_errors(monkeypatch):
    import core.llm as llm_mod

    class _Boom:
        def _ensure_connected(self):
            raise RuntimeError("boom")

    monkeypatch.setattr(llm_mod, "_get_mcp_manager", lambda: _Boom())
    monkeypatch.setattr(llm_mod, "_mcp_first_wait_done", False)

    assert llm_mod.warm_mcp_connection() is False
    assert llm_mod._mcp_first_wait_done is True
