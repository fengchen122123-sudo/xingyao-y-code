"""控制台入口（console_scripts 的 xingyaocode / ycode）参数解析与分发。"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import main

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_parse_cli_args_prompt_and_session():
    args, serve_subcommand = main._parse_cli_args(["-p", "hello", "--session", "s1"])

    assert args.prompt == "hello"
    assert args.session == "s1"
    assert serve_subcommand is False
    assert args.serve is False


def test_parse_cli_args_serve_subcommand_with_lan():
    args, serve_subcommand = main._parse_cli_args(
        ["serve", "--port", "8123", "--lan"]
    )

    assert serve_subcommand is True
    assert args.port == 8123
    assert args.lan is True


def test_parse_cli_args_help_exits_zero_with_usage(capsys):
    with pytest.raises(SystemExit) as excinfo:
        main._parse_cli_args(["--help"])

    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "-p" in out
    assert "--prompt" in out
    assert "--session" in out


def test_run_cli_is_wrapper_preserving_original():
    assert hasattr(main.run_cli, "__wrapped__")
    assert main.run_cli.__name__ == "run_cli"
    # functools.wraps 保留原函数名，且被包装的原函数仍可取出
    assert callable(main.run_cli.__wrapped__)


def test_run_cli_entry_headless_exits_with_exit_code(monkeypatch):
    calls = {}

    def fake_run_headless(prompt=None, session_name=None):
        calls["prompt"] = prompt
        calls["session_name"] = session_name
        return 0

    monkeypatch.setattr(main, "run_headless", fake_run_headless)

    with pytest.raises(SystemExit) as excinfo:
        main._run_cli_entry(["-p", "hi"], interactive_func=lambda: None)

    assert excinfo.value.code == 0
    assert calls == {"prompt": "hi", "session_name": None}


def test_run_cli_entry_headless_propagates_nonzero(monkeypatch):
    monkeypatch.setattr(main, "run_headless", lambda prompt=None, session_name=None: 1)

    with pytest.raises(SystemExit) as excinfo:
        main._run_cli_entry(["-p", "hi", "--session", "s9"], interactive_func=lambda: None)

    assert excinfo.value.code == 1


def test_run_cli_entry_without_args_calls_interactive_func(monkeypatch):
    interactive_calls = []

    def fake_interactive():
        interactive_calls.append("called")

    # 确保无参数路径不会真的进入 headless
    def _fail_headless(*args, **kwargs):  # pragma: no cover - 不应被调用
        raise AssertionError("无参数时不应进入 headless 路径")

    monkeypatch.setattr(main, "run_headless", _fail_headless)

    result = main._run_cli_entry([], interactive_func=fake_interactive)

    assert len(interactive_calls) == 1
    assert result is None


def test_setup_py_py_modules_includes_config():
    setup_source = (REPO_ROOT / "setup.py").read_text(encoding="utf-8")
    tree = ast.parse(setup_source)

    py_modules = None
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id == "setup":
            for keyword in node.keywords:
                if keyword.arg != "py_modules":
                    continue
                py_modules = ast.literal_eval(keyword.value)
    assert py_modules is not None, "setup.py 中未找到 py_modules 声明"
    assert "config" in py_modules
    assert "main" in py_modules


def test_console_scripts_point_to_main_run_cli():
    setup_source = (REPO_ROOT / "setup.py").read_text(encoding="utf-8")
    assert "main:run_cli" in setup_source
