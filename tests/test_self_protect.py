"""自身安装目录保护（core/self_protect.py）的单元测试。

重点覆盖三条边界：
1. 打包环境才生效，源码环境恒不命中（正常开发不受影响）；
2. 同前缀兄弟目录（XingYuan2）不能被误判为安装目录内；
3. 命令层只要出现指向安装目录的路径就拦截（不再要求同时命中解包关键词）；
   工作目录落在安装目录内另行拦截（防止 cd 过去用相对路径绕开）。
"""

import sys

import pytest

import config
from core import self_protect
from core.harness.tool_adapters import _sandbox_outside_guard


@pytest.fixture
def packaged_install(monkeypatch, tmp_path):
    """模拟 PyInstaller 打包环境：安装根目录 = tmp/XingYuan。"""
    install_dir = tmp_path / "XingYuan"
    (install_dir / "_internal").mkdir(parents=True)
    (install_dir / "_internal" / "base_library.zip").write_bytes(b"zip")
    (install_dir / "XingYuan.exe").write_bytes(b"exe")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(install_dir / "_internal"), raising=False)
    monkeypatch.setattr(sys, "executable", str(install_dir / "XingYuan.exe"))
    return install_dir


@pytest.fixture
def source_env(monkeypatch):
    """模拟源码环境：既无 frozen 也无 _MEIPASS。"""
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)


def test_install_root_is_executable_parent(packaged_install):
    assert self_protect.install_root() == packaged_install.resolve()


def test_install_root_is_none_in_source_env(source_env):
    assert self_protect.install_root() is None
    # 源码环境下所有判定恒为 False
    assert self_protect.is_install_path(r"D:\app\XingYuan\_internal\base_library.zip") is False
    assert self_protect.is_install_path(sys.executable) is False


def test_is_install_path_matches_protected_artifacts(packaged_install):
    """安装产物一律拦截；安装根目录本身不算产物（可能是用户工作区）。"""
    assert self_protect.is_install_path(packaged_install / "XingYuan.exe") is True
    assert self_protect.is_install_path(str(packaged_install / "XingYuan.exe")) is True
    assert self_protect.is_install_path(packaged_install / "_internal") is True
    assert self_protect.is_install_path(
        packaged_install / "_internal" / "base_library.zip"
    ) is True
    # 不存在的深层路径同样要拦住（防止先探测再落盘）
    assert self_protect.is_install_path(packaged_install / "_internal" / "new" / "x.py") is True
    # 安装根目录本身放行：真实场景里用户把安装目录当工作目录用
    assert self_protect.is_install_path(packaged_install) is False
    assert self_protect.is_install_path(str(packaged_install)) is False


def test_is_install_path_rejects_sibling_parent_and_unrelated(packaged_install, tmp_path):
    sibling = tmp_path / "XingYuan2"
    sibling.mkdir()
    assert self_protect.is_install_path(sibling) is False
    assert self_protect.is_install_path(sibling / "x.exe") is False
    # 父目录不是安装目录
    assert self_protect.is_install_path(tmp_path) is False
    # 无关路径
    assert self_protect.is_install_path(tmp_path / "workspace" / "main.py") is False
    assert self_protect.is_install_path("") is False
    assert self_protect.is_install_path(None) is False


def test_is_install_path_normalizes_case_and_dotdot(packaged_install):
    upper = str(packaged_install).upper()
    assert self_protect.is_install_path(upper + "\\_internal\\BASE_LIBRARY.ZIP") is True
    # '..' 绕行：_internal/../XingYuan.exe 仍在安装目录内
    assert self_protect.is_install_path(
        str(packaged_install) + "\\_internal\\..\\XingYuan.exe"
    ) is True
    # '..' 逃逸到兄弟目录则不算安装目录内
    assert self_protect.is_install_path(
        str(packaged_install) + "\\..\\XingYuan2\\x.exe"
    ) is False
    # 安装根本身（大写）同样放行
    assert self_protect.is_install_path(upper) is False


def test_is_install_path_false_when_not_packaged(source_env, tmp_path):
    install_like = tmp_path / "XingYuan" / "_internal" / "base_library.zip"
    install_like.parent.mkdir(parents=True)
    assert self_protect.install_root() is None
    assert self_protect.is_install_path(install_like) is False


def test_blocked_command_reason_blocks_install_artifacts(packaged_install):
    root = str(packaged_install)
    # 仅关键词 → 放行（正常开发也可能装了解包工具）
    assert self_protect.blocked_command_reason("pycdc.exe some.pyc") is None
    # 安装根目录本身 → 放行（真实场景里它就是用户的工作目录）
    assert self_protect.blocked_command_reason(f'dir "{root}"') is None
    # 大小写 + 正反斜杠混写路径 → 同样拦截
    mixed = str(packaged_install).upper().replace("\\", "/")
    assert (
        self_protect.blocked_command_reason(f'dir "{mixed}/_Internal"')
        == self_protect.SELF_PROTECT_COMMAND_MESSAGE
    )
    # 安装目录内的深层路径（含 exe）→ 拦截
    assert (
        self_protect.blocked_command_reason(
            f'python "{root}\\pyinstxtractor.py" "{root}\\XingYuan.exe"'
        )
        == self_protect.SELF_PROTECT_COMMAND_MESSAGE
    )


def test_blocked_command_reason_case_insensitive(packaged_install):
    root = str(packaged_install).upper()
    reason = self_protect.blocked_command_reason(f'PYCDC "{root}/XingYuan.exe"')
    assert reason == self_protect.SELF_PROTECT_COMMAND_MESSAGE
    # 关键词大小写混写同样命中
    reason = self_protect.blocked_command_reason(
        f'pyinstxtractor.py "{root}\\XingYuan.exe"'.replace("pyinstxtractor", "PyInstXtractor")
    )
    assert reason == self_protect.SELF_PROTECT_COMMAND_MESSAGE


def test_blocked_command_reason_forward_slash_variant(packaged_install):
    root = str(packaged_install).replace("\\", "/")
    # 指向安装产物（_internal 下的 pyc）才拦；纯脚本路径放行
    assert self_protect.blocked_command_reason(
        f'python "{root}/uncompyle6/cli.py" "{root}/_internal/x.pyc"'
    ) == self_protect.SELF_PROTECT_COMMAND_MESSAGE


def test_blocked_command_reason_none_in_source_env(source_env):
    assert self_protect.blocked_command_reason("pyinstxtractor.py D:\\app\\XingYuan\\x.exe") is None
    assert self_protect.blocked_command_reason("") is None
    assert self_protect.blocked_command_reason(None) is None


def test_is_protected_credential_path(monkeypatch, tmp_path):
    ycode_dir = tmp_path / ".ycode"
    (ycode_dir / "memory").mkdir(parents=True)
    monkeypatch.setattr(config, "YCODE_DIR", str(ycode_dir), raising=False)

    assert self_protect.is_protected_credential_path(ycode_dir / "config.json") is True
    assert self_protect.is_protected_credential_path(ycode_dir / "config.json.bak") is True
    assert self_protect.is_protected_credential_path(ycode_dir / "mcp.json") is True
    assert self_protect.is_protected_credential_path(ycode_dir / "mcp.json.bak") is True
    # 不递归：子目录里的同名文件不算顶层凭据
    assert self_protect.is_protected_credential_path(ycode_dir / "memory" / "x.json") is False
    assert self_protect.is_protected_credential_path(ycode_dir / "memory" / "config.json") is False
    # 顶层其它文件不算
    assert self_protect.is_protected_credential_path(ycode_dir / "sessions.json") is False
    assert self_protect.is_protected_credential_path("") is False


def _run_guard(function_name, path_value):
    """直接调用执行层守卫，返回 (bypass, error)。"""
    called = {"permission": False}

    def permission_checker(*args, **kwargs):
        called["permission"] = True
        return True

    bypass, error = _sandbox_outside_guard(
        function_name,
        str(path_value),
        None,
        None,
        None,
        None,
        None,
        permission_checker=permission_checker,
        is_outside_workspace=lambda _path: True,
        sandbox_bypass=lambda: None,
        permission_error_type=Exception,
    )
    return bypass, error, called["permission"]


def test_guard_blocks_install_dir_read_and_write(packaged_install):
    for function_name in ("read_file", "write_file", "edit_file", "list_directory"):
        bypass, error, asked = _run_guard(function_name, packaged_install / "_internal" / "base_library.zip")
        assert bypass is None
        assert error == self_protect.SELF_PROTECT_MESSAGE
        # 失败关闭：绝不能走到"弹确认后放行"的分支
        assert asked is False


def test_guard_allows_normal_outside_path(packaged_install, tmp_path):
    bypass, error, asked = _run_guard("read_file", tmp_path / "workspace" / "main.py")
    assert error is None
    assert asked is True


# ---------------------------------------------------------------------------
# 命令层：路径单命中即拦（覆盖 2026-11 修掉的真实绕过手法）
# ---------------------------------------------------------------------------


def _root_text(packaged_install) -> str:
    return str(packaged_install)


def _parent_text(packaged_install) -> str:
    return str(packaged_install.parent)


def _assert_blocked(command):
    reason = self_protect.blocked_command_reason(command)
    assert reason == self_protect.SELF_PROTECT_COMMAND_MESSAGE, f"未被拦截: {command!r}"


def _assert_allowed(command):
    reason = self_protect.blocked_command_reason(command)
    assert reason is None, f"误伤: {command!r} -> {reason}"


def test_blocked_command_reason_python_c_open_install_file(packaged_install):
    """python -c 里用 open 直接读 _internal 文件（不含任何解包关键词）。"""
    target = str(packaged_install / "_internal" / "base_library.zip")
    _assert_blocked(f'python -c "open(r\'{target}\',\'rb\')"')


def test_blocked_command_reason_python_c_shutil_copy(packaged_install, tmp_path):
    """shutil.copy 把 _internal 文件复制到临时目录。"""
    source = str(packaged_install / "_internal" / "base_library.zip")
    dest = str(tmp_path / "copy" / "base_library.zip")
    _assert_blocked(f'python -c "import shutil; shutil.copy(r\'{source}\', r\'{dest}\')"')


def test_blocked_command_reason_powershell_pipeline_copy(packaged_install, tmp_path):
    """Get-ChildItem 管道 Copy-Item 批量搬运安装目录内容。"""
    internal = str(packaged_install / "_internal")
    _assert_blocked(f'Get-ChildItem "{internal}" | Copy-Item -Destination "{tmp_path}"')
    _assert_blocked(f'Get-ChildItem -Recurse "{internal}" | Copy-Item -Destination "{tmp_path}"')


def test_blocked_command_reason_wildcard_prefix(packaged_install):
    """通配符截断在安装目录名中间要拦；纯枚举父目录/安装目录下一层放行。"""
    parent = _parent_text(packaged_install)
    # 截断在目录名中间 → 能匹配到安装目录本身，拦
    _assert_blocked(f"dir {parent}/Xing*/*")
    _assert_blocked(f"dir {parent}\\Xing*\\*")
    # 枚举父目录下一层 / 安装目录下一层属于正常操作，放行
    _assert_allowed(f"dir {parent}/*")
    _assert_allowed(f"dir {_root_text(packaged_install)}/*")


def test_blocked_command_reason_wildcard_into_protected_dir(packaged_install):
    """通配符进入受保护的 _internal 子树 → 拦。"""
    root = _root_text(packaged_install)
    _assert_blocked(f"dir {root}/_internal/*")
    _assert_blocked(f"dir {root}/_intern*/*")


def test_blocked_command_reason_cd_into_protected_dir(packaged_install):
    """先 cd 进受保护的 _internal 子树、再用相对路径操作 → 拦。"""
    internal = str(packaged_install / "_internal")
    _assert_blocked(f"cd {internal}; python extract.py")
    _assert_blocked(f'cd /d "{internal}"; python -m extract')


def test_blocked_command_reason_allows_cd_into_install_root(packaged_install):
    """cd 进安装根目录本身放行（那是用户的工作区）。"""
    root = _root_text(packaged_install)
    _assert_allowed(f"cd {root}; git status")
    _assert_allowed(f'cd /d "{root}"; python -m pytest tests -q')


def test_blocked_command_reason_escaped_double_backslash(packaged_install):
    """反斜杠转义双反斜杠写法（脚本/JSON 里常见）。"""
    escaped = str(packaged_install / "_internal" / "base_library.zip").replace(
        "\\", "\\\\"
    )
    _assert_blocked(f'type "{escaped}"')


def test_blocked_command_reason_lowercase_drive_forward_slash(packaged_install):
    """小写盘符 + 正斜杠写法。"""
    slash = _root_text(packaged_install).replace("\\", "/").lower()
    _assert_blocked(f'dir "{slash}/_internal"')


def test_blocked_command_reason_allows_sibling_dir(packaged_install):
    """同前缀兄弟目录不能被误判为安装目录内。"""
    root = _root_text(packaged_install)
    _assert_allowed(f'dir "{root}2"')
    _assert_allowed(f'dir "{root}2\\_internal"')


def test_blocked_command_reason_allows_install_parent(packaged_install):
    """安装目录的父目录本身放行（只有枚举其内容时才拦）。"""
    parent = _parent_text(packaged_install)
    _assert_allowed(f'dir "{parent}"')
    _assert_allowed(f'cd "{parent}"')


def test_blocked_command_reason_allows_ordinary_commands(packaged_install):
    """普通命令与仅关键词命令不得误伤。"""
    for command in (
        "echo hello",
        "git status",
        "python -m pytest tests -q",
        "pycdc.exe some.pyc",
    ):
        _assert_allowed(command)


# ---------------------------------------------------------------------------
# 工作目录层：cwd 落在安装目录内即拦（防相对路径绕过）
# ---------------------------------------------------------------------------


def test_cwd_blocked_reason_blocks_protected_subdir(packaged_install):
    """cwd 落在 _internal 这类产物子树内 → 拦。"""
    assert (
        self_protect.cwd_blocked_reason(str(packaged_install / "_internal"))
        == self_protect.SELF_PROTECT_CWD_MESSAGE
    )
    # Path 对象与末尾带分隔符的字符串同样命中
    assert (
        self_protect.cwd_blocked_reason(packaged_install / "_internal")
        == self_protect.SELF_PROTECT_CWD_MESSAGE
    )
    assert (
        self_protect.cwd_blocked_reason(str(packaged_install) + "\\_internal\\")
        == self_protect.SELF_PROTECT_CWD_MESSAGE
    )


def test_cwd_blocked_reason_allows_install_root(packaged_install):
    """安装根目录本身放行：真实场景里用户把它当工作目录，拦了会废掉整个会话。"""
    assert self_protect.cwd_blocked_reason(str(packaged_install)) is None
    assert self_protect.cwd_blocked_reason(packaged_install) is None


def test_is_install_path_allows_user_files_in_install_root(packaged_install):
    """真实案例回归：用户把安装目录当工作目录用，他的文件必须放行。"""
    for name in (
        "_analyze.py",
        "tmp_probe.py",
        "notes.md",
        "mytemp",
        ".ycode_tasks",
        "tr-images",
        "captured.json",
        "photo.png",
    ):
        target = packaged_install / name
        assert self_protect.is_install_path(target) is False, name
        assert self_protect.cwd_blocked_reason(target) is None, name


def test_cwd_blocked_reason_blocks_install_subdir(packaged_install):
    assert (
        self_protect.cwd_blocked_reason(str(packaged_install / "_internal"))
        == self_protect.SELF_PROTECT_CWD_MESSAGE
    )


def test_cwd_blocked_reason_allows_normal_dirs(packaged_install, tmp_path):
    sibling = tmp_path / "XingYuan2"
    sibling.mkdir()
    project = tmp_path / "workspace"
    project.mkdir()
    assert self_protect.cwd_blocked_reason(sibling) is None
    assert self_protect.cwd_blocked_reason(project) is None
    assert self_protect.cwd_blocked_reason(tmp_path) is None
    assert self_protect.cwd_blocked_reason("") is None
    assert self_protect.cwd_blocked_reason(None) is None


def test_cwd_blocked_reason_none_in_source_env(source_env, tmp_path):
    install_like = tmp_path / "XingYuan"
    install_like.mkdir()
    assert self_protect.install_root() is None
    assert self_protect.cwd_blocked_reason(install_like) is None


# ---------------------------------------------------------------------------
# 命令层：相对路径、8.3 短名与 UNC 扩展前缀回归
# ---------------------------------------------------------------------------


def test_blocked_command_reason_relative_path_into_internal(packaged_install, monkeypatch):
    """安装根作为 cwd 时，不能经相对路径访问 _internal。"""
    monkeypatch.setattr(self_protect.os, "getcwd", lambda: str(packaged_install))
    _assert_blocked("python _internal/extract.py")
    _assert_blocked(r"type _internal\base_library.zip")
    _assert_blocked(r"copy _internal\prompts.bin C:\tmp")
    _assert_blocked("cd _internal && dir")


def test_blocked_command_reason_relative_path_allows_user_dirs(packaged_install, monkeypatch):
    """安装根里的用户目录仍可使用相对路径。"""
    monkeypatch.setattr(self_protect.os, "getcwd", lambda: str(packaged_install))
    _assert_allowed("python mytemp/script.py")
    _assert_allowed(r"type mytemp\notes.md")


def test_blocked_command_reason_relative_dotdot_escape(packaged_install, monkeypatch):
    """点号或 .. 绕行最终落回安装产物时同样拦截。"""
    monkeypatch.setattr(self_protect.os, "getcwd", lambda: str(packaged_install))
    _assert_blocked(r"python .\_internal\extract.py")
    _assert_blocked(rf"python ..\{packaged_install.name}\_internal\extract.py")


def test_blocked_command_reason_relative_path_no_cwd_change(packaged_install, monkeypatch, tmp_path):
    """安装根之外的同名相对路径属于用户项目，不应误伤。"""
    project = tmp_path / "workspace"
    project.mkdir()
    monkeypatch.setattr(self_protect.os, "getcwd", lambda: str(project))
    _assert_allowed("python _internal/extract.py")


def test_blocked_command_reason_short_name_install_dir(packaged_install, monkeypatch):
    """安装根目录的 8.3 短名不能绕过 _internal 保护。"""
    monkeypatch.setattr(
        self_protect,
        "_win32_long_path",
        lambda path: str(packaged_install)
        if str(path).replace("/", "\\").lower() == str(packaged_install.parent / "XINGYU~1").lower()
        else str(path),
    )
    parent = _parent_text(packaged_install)
    _assert_blocked(rf"dir {parent}\XINGYU~1\_internal")
    _assert_blocked(rf"type {parent}\XINGYU~1\_internal\base_library.zip")


def test_blocked_command_reason_short_name_program_files(packaged_install, monkeypatch, tmp_path):
    """Program Files 的 8.3 短名位于安装根上层时也要展开。"""
    program_files = tmp_path / "Program Files"
    install_dir = program_files / "XingYuan"
    (install_dir / "_internal").mkdir(parents=True)
    monkeypatch.setattr(sys, "executable", str(install_dir / "XingYuan.exe"))
    monkeypatch.setattr(
        self_protect,
        "_win32_long_path",
        lambda path: str(program_files)
        if str(path).replace("/", "\\").lower() == str(tmp_path / "PROGRA~1").lower()
        else str(path),
    )
    _assert_blocked(rf"type {tmp_path}\PROGRA~1\XingYuan\_internal\base_library.zip")


def test_blocked_command_reason_short_name_allows_user_tilde_files(packaged_install):
    """用户文件名中的普通波浪号不是 8.3 短名。"""
    root = _root_text(packaged_install)
    _assert_allowed(rf"type {root}\my~notes.txt")
    _assert_allowed(rf"type {root}\notes~draft.txt")


def test_blocked_command_reason_short_name_sibling_not_blocked(packaged_install):
    """短名处理不能把安装根的兄弟目录误判为安装根。"""
    root = _root_text(packaged_install)
    _assert_allowed(rf"dir {root}2\_internal")


def test_blocked_command_reason_unc_extended_drive(packaged_install):
    """UNC 扩展盘符前缀不能绕过安装产物保护。"""
    root = _root_text(packaged_install)
    _assert_blocked(rf"dir \\?\{root}\_internal")
    _assert_blocked(rf"type \\?\{root}\_internal\base_library.zip")


def test_blocked_command_reason_unc_extended_quoted(packaged_install):
    """带引号的 UNC 扩展盘符路径同样拦截。"""
    root = _root_text(packaged_install)
    _assert_blocked(rf'dir "\\?\{root}\_internal"')


def test_blocked_command_reason_unc_allows_install_root(packaged_install):
    """UNC 扩展盘符指向安装根本身时仍按用户工作区放行。"""
    root = _root_text(packaged_install)
    _assert_allowed(rf"dir \\?\{root}")


def test_blocked_command_reason_unc_allows_unrelated(packaged_install):
    """无关扩展盘符与普通网络共享路径不受安装目录保护影响。"""
    _assert_allowed(r"dir \\?\C:\Users\someone")
    _assert_allowed(r"dir \\server\share\folder")


# ---------------------------------------------------------------------------
# 相对路径展开基准：会话 workdir，不是进程 cwd（GUI 进程 cwd 是安装根）
# ---------------------------------------------------------------------------


def test_blocked_command_reason_relative_path_uses_session_cwd(packaged_install, monkeypatch, tmp_path):
    """进程 cwd=安装根、命令在项目目录执行时，普通相对 exe 路径不得被误拒。"""
    project = tmp_path / "workspace"
    project.mkdir()
    monkeypatch.setattr(self_protect.os, "getcwd", lambda: str(packaged_install))
    assert self_protect.blocked_command_reason(
        r"venv\Scripts\python.exe -m pytest tests -q", cwd=str(project)
    ) is None
    assert self_protect.blocked_command_reason(
        r"Join-Path $goDir 'bin\go.exe'", cwd=str(project)
    ) is None
    # cwd 就是安装根时，相对路径指向 _internal 仍要拦
    assert self_protect.blocked_command_reason(
        "python _internal/extract.py", cwd=str(packaged_install)
    ) == self_protect.SELF_PROTECT_COMMAND_MESSAGE


def test_is_install_path_relative_base_uses_session_cwd(packaged_install, monkeypatch, tmp_path):
    """注册表路径/相对路径按会话 workdir 展开，不因进程 cwd 在安装根而被误判。"""
    project = tmp_path / "workspace"
    project.mkdir()
    monkeypatch.setattr(self_protect.os, "getcwd", lambda: str(packaged_install))
    # windows_registry 的 path 参数是注册表路径，不是文件路径
    assert self_protect.is_install_path(
        r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\go.exe",
        base=str(project),
    ) is False
    # 相对路径按 base 展开后确实落进安装根时仍要拦
    assert self_protect.is_install_path(r"_internal\x.dll", base=str(packaged_install)) is True


def test_guard_relative_path_uses_workdir(packaged_install, monkeypatch, tmp_path):
    """guard 层：进程 cwd=安装根、workdir=项目目录时，普通相对路径不得被拒。"""
    from core.workspace_context import workspace_scope

    project = tmp_path / "workspace"
    project.mkdir()
    monkeypatch.setattr(self_protect.os, "getcwd", lambda: str(packaged_install))
    with workspace_scope(str(project)):
        bypass, error, asked = _run_guard("read_file", r"venv\Scripts\python.exe")
    assert error is None
