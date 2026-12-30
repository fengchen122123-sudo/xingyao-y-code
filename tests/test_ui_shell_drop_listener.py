from __future__ import annotations

from core.ui_shell import register_drop_listener


class _FakeBody:
    def __init__(self, node_id: str):
        self._node_id = node_id
        self.handlers: list[tuple[str, object]] = []

    def on(self, event: str, callback) -> None:
        self.handlers.append((event, callback))


class _FakeDom:
    def __init__(self):
        self.bodies: list[_FakeBody] = []

    def get_element(self, selector: str):
        assert selector == "body"
        return self.bodies.pop(0) if self.bodies else None


class _FakeLoaded:
    def __init__(self):
        self.callbacks: list = []

    def __iadd__(self, item):
        self.callbacks.append(item)
        return self

    def fire(self) -> None:
        for callback in list(self.callbacks):
            callback()


class _FakeEvents:
    def __init__(self):
        self.loaded = _FakeLoaded()


class _FakeWindow:
    def __init__(self):
        self.dom = _FakeDom()
        self.events = _FakeEvents()


def test_drop_listener_is_installed_on_first_load_and_every_reload():
    window = _FakeWindow()
    received: list = []
    register_drop_listener(window, received.append)

    first_body = _FakeBody("node-1")
    window.dom.bodies.append(first_body)
    window.events.loaded.fire()
    assert [event for event, _ in first_body.handlers] == ["drop"]

    handler = first_body.handlers[0][1]
    handler({"dataTransfer": {"files": [
        {"name": "run.bat", "pywebviewFullPath": r"C:\work\run.bat"},
    ]}})
    assert received == [[{"name": "run.bat", "path": r"C:\work\run.bat"}]]

    # 整页刷新后新 document 的 body 节点 id 变了：必须重新挂载监听，
    # 否则页面刷新后的拖放再也拿不到 pywebviewFullPath
    second_body = _FakeBody("node-2")
    window.dom.bodies.append(second_body)
    window.events.loaded.fire()
    assert [event for event, _ in second_body.handlers] == ["drop"]

    second_handler = second_body.handlers[0][1]
    second_handler({"dataTransfer": {"files": [
        {"name": "a.py", "pywebviewFullPath": r"C:\work\a.py"},
    ]}})
    assert received[-1] == [{"name": "a.py", "path": r"C:\work\a.py"}]


def test_drop_listener_skips_duplicate_loaded_for_same_body():
    window = _FakeWindow()
    register_drop_listener(window, lambda items: None)

    body = _FakeBody("node-same")
    window.dom.bodies.extend([body, body])
    window.events.loaded.fire()
    window.events.loaded.fire()

    assert len(body.handlers) == 1


def test_drop_listener_ignores_files_without_full_path():
    window = _FakeWindow()
    received: list = []
    register_drop_listener(window, received.append)

    body = _FakeBody("node-1")
    window.dom.bodies.append(body)
    window.events.loaded.fire()
    handler = body.handlers[0][1]
    handler({"dataTransfer": {"files": [{"name": "x.bat"}]}})
    assert received == []


def test_drop_listener_survives_missing_body_then_installs_on_next_load():
    window = _FakeWindow()
    register_drop_listener(window, lambda items: None)

    window.dom.bodies.append(None)  # 首次 loaded 时 body 尚未可取
    window.events.loaded.fire()

    body = _FakeBody("node-1")
    window.dom.bodies.append(body)
    window.events.loaded.fire()
    assert [event for event, _ in body.handlers] == ["drop"]
