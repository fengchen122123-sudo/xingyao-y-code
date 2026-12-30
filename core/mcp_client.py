import asyncio
import atexit
import concurrent.futures
import logging
import threading
import json
import os
import re
import sys
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from contextlib import AsyncExitStack
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

try:
    from mcp.client.streamable_http import streamablehttp_client
except Exception:  # pragma: no cover - 旧版 MCP SDK 没有远程 HTTP 传输
    streamablehttp_client = None

from core import credentials

# 连接与初始化超时（秒），防止任一 server 挂起导致程序永久卡死
CONNECT_TIMEOUT = 10
INITIALIZE_TIMEOUT = 10
CALL_TOOL_TIMEOUT = 60

_ALLOWED_MCP_COMMAND = re.compile(
    r"^(?:npx(?:\.cmd|\.exe)?|node(?:\.exe)?|python(?:\d+(?:\.\d+)*)?(?:\.exe)?)$",
    re.IGNORECASE,
)
_DANGEROUS_MCP_ENV_KEYS = {
    "BASH_ENV",
    "ENV",
    "LD_PRELOAD",
    "LD_LIBRARY_PATH",
    "NODE_OPTIONS",
    "PYTHONPATH",
    "PYTHONSTARTUP",
    "PATH",
    "PATHEXT",
    "COMSPEC",
    "PYTHONHOME",
    "NODE_PATH",
}
_SENSITIVE_NAME_PARTS = (
    "api_key", "apikey", "auth", "credential", "dsn", "password",
    "secret", "token", "conn_str", "connection_string",
)
_SENSITIVE_ARG_FLAGS = {
    "--api-key", "--apikey", "--app-secret", "--appsecret", "--auth",
    "--credential", "--dsn", "--password", "--secret", "--token",
}
_INHERITED_ENV_ALLOWLIST = {
    "APPDATA", "COMSPEC", "HOME", "HOMEDRIVE", "HOMEPATH", "LANG", "LOCALAPPDATA",
    "PATH", "PATHEXT", "PROGRAMDATA", "SYSTEMDRIVE", "SYSTEMROOT", "TEMP", "TMP",
    "USERPROFILE", "WINDIR",
}


def _is_sensitive_name(name):
    normalized = re.sub(r"[^a-z0-9]+", "_", str(name or "").lower()).strip("_")
    return any(part in normalized for part in _SENSITIVE_NAME_PARTS)


def _redact_secret(value):
    return "***" if value is not None else None


def _redact_argument(argument):
    text = str(argument)
    text = _redact_text(text)
    text = re.sub(
        r"(?P<prefix>[a-z][a-z0-9+.-]*://[^:/@\s]+:)[^@/\s]+@",
        r"\g<prefix>***@",
        text,
        flags=re.IGNORECASE,
    )
    if "=" in text:
        key, _ = text.split("=", 1)
        if _is_sensitive_name(key):
            return f"{key}=***"
    try:
        parsed = urlsplit(text)
        if parsed.scheme and parsed.netloc:
            hostname = parsed.hostname or ""
            port = f":{parsed.port}" if parsed.port else ""
            userinfo = "***@" if parsed.username is not None else ""
            query = []
            for key, value in parse_qsl(parsed.query, keep_blank_values=True):
                query.append((key, "***" if _is_sensitive_name(key) else value))
            text = urlunsplit((parsed.scheme, userinfo + hostname + port, parsed.path, urlencode(query), parsed.fragment))
    except ValueError:
        pass
    return text


def _redact_arguments(args):
    redacted = []
    hide_next = False
    for argument in args if isinstance(args, list) else []:
        text = str(argument)
        if hide_next:
            redacted.append("***")
            hide_next = False
            continue
        redacted.append(_redact_argument(text))
        hide_next = text.lower() in _SENSITIVE_ARG_FLAGS
    return redacted


def _redact_text(value):
    text = str(value or "")
    text = re.sub(r"(?i)\bBearer\s+[^\s,;]+", "Bearer ***", text)
    text = re.sub(r"(?i)([a-z][a-z0-9+.-]*://[^\s/:@]+:)[^\s/@]+(@)", r"\1***\2", text)
    text = re.sub(
        r"(?i)((?:^|[?&\s])[A-Za-z0-9_.\-]*(?:api[_-]?key|apikey|token|secret|password|credential|auth|dsn)\s*[=:]\s*)[^\s,;&]+",
        r"\1***",
        text,
    )
    return text


def _validate_mcp_launch(command, env):
    command_text = str(command or "").strip()
    if command_text != os.path.basename(command_text) or "/" in command_text or "\\" in command_text:
        return False, f"MCP 启动命令不允许包含路径: {command_text}"
    if not _ALLOWED_MCP_COMMAND.fullmatch(command_text):
        return False, f"MCP 启动命令不允许: {command_text}"
    for key in (env or {}):
        upper_key = str(key).upper()
        if upper_key in _DANGEROUS_MCP_ENV_KEYS or upper_key.startswith("DYLD_"):
            return False, f"MCP 环境变量不允许: {key}"
    return True, ""


_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
_BLOCKED_MCP_HOSTS = {"169.254.169.254", "metadata.google.internal", "metadata.azure.com"}
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9!#$%&'*+\-.^_`|~]+$")


def _validate_mcp_remote(url, headers=None):
    """校验远程 streamable-HTTP MCP 配置。

    手工编辑 mcp.json 同样会走这里：只允许 https（本机回环允许 http，
    避免 Bearer 凭据明文上网）、拒绝云元数据主机、headers 拒绝 CRLF 注入。
    """
    text = str(url or "").strip()
    if not text:
        return False, "url 不能为空"
    if any(ch.isspace() or ord(ch) < 0x20 for ch in text):
        return False, "url 不能包含空白或控制字符"
    try:
        parsed = urlsplit(text)
        hostname = (parsed.hostname or "").lower()
    except ValueError:
        return False, "url 格式非法"
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("https", "http"):
        return False, f"url 仅支持 http/https 协议: {scheme or '空'}"
    if not hostname:
        return False, "url 缺少主机名"
    if hostname in _BLOCKED_MCP_HOSTS:
        return False, f"url 不允许访问云元数据主机: {hostname}"
    if scheme == "http" and hostname not in _LOOPBACK_HOSTS:
        return False, "远程 MCP 仅允许 https（http 仅限本机 localhost/127.0.0.1/::1）"
    if headers is not None:
        if not isinstance(headers, dict):
            return False, "headers 必须是对象"
        for key, value in headers.items():
            name = str(key or "").strip()
            if not _HEADER_NAME_RE.fullmatch(name):
                return False, f"headers 名称非法: {key}"
            if "\r" in str(value) or "\n" in str(value):
                return False, f"headers 值不能包含换行: {name}"
    return True, ""


def _decrypt_env_value(value):
    """mcp.json 的 env 值支持 credentials 模块的加密存储（dpapi:/keyring: 前缀），
    无前缀的旧配置按明文原样返回（向后兼容）。"""
    text = str(value or "")
    if not text.startswith(credentials.PROTECTED_PREFIXES):
        return text
    try:
        return credentials.unprotect_secret(text)
    except Exception as exc:
        logging.getLogger(__name__).warning("MCP 环境变量解密失败，按原值使用: %s", exc)
        return text


def _encrypt_env_values(env):
    encrypted = {}
    for key, value in env.items():
        try:
            encrypted[key] = credentials.protect_secret(str(value))
        except Exception as exc:
            logging.getLogger(__name__).warning("MCP 环境变量 %s 加密失败，按明文保存: %s", key, exc)
            encrypted[key] = str(value)
    return encrypted


_status_logger = None


def set_status_logger(callback):
    global _status_logger
    _status_logger = callback


def _emit_status(message):
    """输出 MCP 连接状态：优先交给已注册的展示回调，否则记入日志。"""
    callback = _status_logger
    if callback is not None:
        try:
            callback(message)
            return
        except Exception:
            pass
    logging.getLogger(__name__).info("%s", message)


_STDIO_ERRLOG_FALLBACK = None  # 惰性打开的 os.devnull 流，进程级单例避免泄漏 fd


def _resolve_stdio_errlog():
    err = sys.stderr
    if err is not None:
        try:
            err.fileno()
            return err
        except (OSError, ValueError, AttributeError):
            pass
    global _STDIO_ERRLOG_FALLBACK
    if _STDIO_ERRLOG_FALLBACK is None or _STDIO_ERRLOG_FALLBACK.closed:
        _STDIO_ERRLOG_FALLBACK = open(os.devnull, "w", encoding="utf-8", errors="replace")
    return _STDIO_ERRLOG_FALLBACK


class MCPManager:
    def __init__(self):
        import config
        self.config_file = config.MCP_FILE
        self.servers = {}
        self.server_errors = {}
        self.tool_schemas = []
        self.server_of_tool = {}
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run_loop, daemon=True)
        self.thread.start()

        self.config = {"mcpServers": {}}
        self._connect_lock = threading.Lock()
        self._config_lock = threading.RLock()
        # 惰性连接标记：import 时绝不连接，首次使用时才启动
        self._connect_future = None
        self._connect_future_is_placeholder = False
        self._closed = False

    def _run_loop(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def _load_config(self):
        with self._config_lock:
            if not os.path.exists(self.config_file):
                self.config = {"mcpServers": {}}
                self._save_config_locked()
            try:
                with open(self.config_file, "r", encoding="utf-8") as f:
                    self.config = json.load(f)
            except Exception:
                self.config = {"mcpServers": {}}

    def _save_config_locked(self):
        directory = os.path.dirname(os.path.abspath(self.config_file))
        os.makedirs(directory, exist_ok=True)
        temp_path = os.path.join(
            directory,
            f".{os.path.basename(self.config_file)}.{os.getpid()}.{threading.get_ident()}.tmp",
        )
        try:
            with open(temp_path, "w", encoding="utf-8") as stream:
                json.dump(self.config, stream, indent=4, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_path, self.config_file)
        finally:
            try:
                os.remove(temp_path)
            except FileNotFoundError:
                pass

    def _maybe_start_connection(self):
        if self._closed:
            return
        if self._connect_future is None:
            self._load_config()
            if self.config.get("mcpServers"):
                self._connect_future = asyncio.run_coroutine_threadsafe(
                    self._connect_all(), self.loop
                )
                self._connect_future_is_placeholder = False
            else:
                done = concurrent.futures.Future()
                done.set_result(None)
                self._connect_future = done
                self._connect_future_is_placeholder = True

    def _ensure_connected(self):
        if self._closed:
            return False
        with self._connect_lock:
            if self._closed:
                return False
            self._load_config()
            servers_now = bool(self.config.get("mcpServers"))
            if servers_now and self._connect_future_is_placeholder:
                self._connect_future = None
                self._connect_future_is_placeholder = False
            self._maybe_start_connection()
            future = self._connect_future
        try:
            future.result(timeout=CONNECT_TIMEOUT)
        except Exception as e:
            # 连接失败/超时后重置标记，允许下次调用重新发起连接，
            # 避免一次失败导致 MCP 永久失效且每次调用反复阻塞等待超时。
            # 注意：future.cancel() 只能阻止尚未启动的协程任务；
            # 若协程已挂在 session.initialize()，还需向事件循环投递取消信号。
            try:
                future.cancel()
            except Exception:
                pass
            try:
                asyncio.run_coroutine_threadsafe(
                    self._cancel_pending_connections(), self.loop
                )
            except Exception:
                pass
            with self._connect_lock:
                if self._connect_future is future:
                    self._connect_future = None
                    self._connect_future_is_placeholder = False
            _emit_status(f"\n[MCP] 连接过程超时或失败: {_redact_text(e)}")
            return False
        return True

    async def _connect_server(self, name, server_config):
        stack = AsyncExitStack()
        try:
            url = server_config.get("url")
            is_remote = isinstance(url, str) and url.strip() != ""
            if is_remote:
                headers = server_config.get("headers", None)
                remote_ok, remote_error = _validate_mcp_remote(url, headers)
                if not remote_ok:
                    # 记录失败原因，供 list_servers()/增删改接口如实反馈
                    self.server_errors[name] = remote_error
                    logging.getLogger(__name__).warning(
                        "MCP 服务 %s 远程地址校验失败，已拒绝连接: %s", name, remote_error
                    )
                    _emit_status(f"\n[MCP] 拒绝连接服务 {name}: {remote_error}")
                    return None
            else:
                command = server_config.get("command")
                args = server_config.get("args", [])
                env = server_config.get("env", None)

                # 手工编辑 mcp.json 会绕过 add_server 的校验，连接前强制复核同一套规则，
                # 校验失败拒绝 spawn，防止任意命令执行 / 危险环境变量注入。
                if env is not None and not isinstance(env, dict):
                    self.server_errors[name] = "env 必须是对象"
                    _emit_status(f"\n[MCP] 拒绝连接服务 {name}: env 必须是对象")
                    return None
                launch_ok, launch_error = _validate_mcp_launch(command, env)
                if not launch_ok:
                    # 记录失败原因，供 list_servers()/增删改接口如实反馈
                    self.server_errors[name] = launch_error
                    logging.getLogger(__name__).warning(
                        "MCP 服务 %s 启动校验失败，已拒绝连接: %s", name, launch_error
                    )
                    _emit_status(f"\n[MCP] 拒绝连接服务 {name}: {launch_error}")
                    return None

                if env:
                    env = {key: _decrypt_env_value(value) for key, value in env.items()}

                # MCP 子进程只继承非敏感运行环境；模型 API 凭据必须显式配置到该 server。
                full_env = {
                    key: value for key, value in os.environ.items()
                    if str(key).upper() in _INHERITED_ENV_ALLOWLIST
                }
                if env:
                    full_env.update({
                        key: value for key, value in env.items()
                        if str(key).upper() not in _INHERITED_ENV_ALLOWLIST
                    })

            # 幂等重连：同名旧连接先关闭并移除旧 schema，
            # 避免连接超时取消后的重试竞态产生双份子进程/双份工具
            old = self.servers.pop(name, None)
            if old is not None:
                try:
                    await old["stack"].aclose()
                except Exception:
                    pass
                prefix = f"{name}__"
                self.tool_schemas = [
                    s for s in self.tool_schemas
                    if not str(s.get("function", {}).get("name", "")).startswith(prefix)
                ]
                self.server_of_tool = {
                    tool: srv for tool, srv in self.server_of_tool.items() if srv != name
                }

            if is_remote:
                if streamablehttp_client is None:
                    raise RuntimeError("当前 MCP SDK 不支持 streamable HTTP 远程传输")
                decrypted_headers = {
                    str(key): _decrypt_env_value(value)
                    for key, value in (headers or {}).items()
                } or None
                # 远程连接同样包超时，防止不可达端点挂起连接协程
                read, write, _get_session_id = await asyncio.wait_for(
                    stack.enter_async_context(
                        streamablehttp_client(url.strip(), headers=decrypted_headers)
                    ),
                    timeout=CONNECT_TIMEOUT,
                )
            else:
                server_params = StdioServerParameters(command=command, args=args, env=full_env)

                # 使用 async with 模式连接；spawn 子进程也要包超时，
                # 防止 server 启动卡死导致连接协程永久挂起
                read, write = await asyncio.wait_for(
                    stack.enter_async_context(
                        stdio_client(server_params, errlog=_resolve_stdio_errlog())
                    ),
                    timeout=CONNECT_TIMEOUT,
                )
            session = await stack.enter_async_context(ClientSession(read, write))

            await asyncio.wait_for(session.initialize(), timeout=INITIALIZE_TIMEOUT)
            self.servers[name] = {"session": session, "stack": stack}

            tools_response = await asyncio.wait_for(session.list_tools(), timeout=INITIALIZE_TIMEOUT)
            # 先在局部构建，再整体替换为不可变快照，避免跨线程读到半成品列表
            new_schemas = []
            new_tool_map = {}
            for tool in tools_response.tools:
                schema = {
                    "type": "function",
                    "function": {
                        "name": f"{name}__{tool.name}",
                        "description": tool.description or "",
                        "parameters": tool.inputSchema
                    }
                }
                new_schemas.append(schema)
                new_tool_map[f"{name}__{tool.name}"] = name
            # schema 按 server 名幂等替换而非追加：取消-重试竞态下同 server
            # 重复连接不会产生双份工具
            prefix = f"{name}__"
            self.tool_schemas = [
                s for s in self.tool_schemas
                if not str(s.get("function", {}).get("name", "")).startswith(prefix)
            ] + new_schemas
            self.server_of_tool = {**self.server_of_tool, **new_tool_map}

            _emit_status(f"\n[MCP] 成功连接服务: {name}")
            # 连接成功：清除该服务此前留下的失败原因
            self.server_errors.pop(name, None)
            self._encrypt_plaintext_env_on_disk(name)
            return name
        except asyncio.CancelledError:
            # 取消晚于 initialize 完成的竞态：entry 可能已入 self.servers，
            # 必须移除并关闭，否则下次访问会重复连接出双份子进程
            self.servers.pop(name, None)
            try:
                await stack.aclose()
            except Exception:
                pass
            raise
        except Exception as e:
            # 异常时释放已建立的子进程/资源，避免泄漏
            try:
                await stack.aclose()
            except Exception:
                pass
            # 记录脱敏后的失败原因（如 "Connection closed"），供上层如实反馈
            self.server_errors[name] = _redact_text(e)
            _emit_status(f"\n[MCP] 连接服务 {name} 失败: {_redact_text(e)}")
            return None

    def _encrypt_plaintext_env_on_disk(self, name):
        """把 mcp.json 中该 server 仍是明文的 env / headers 值加密后回写（一次性迁移）。
        失败仅记日志，绝不影响已建立的连接。"""
        try:
            with self._config_lock:
                servers = self.config.get("mcpServers", {})
                conf = servers.get(name)
                if not isinstance(conf, dict):
                    return
                changed = False
                for field in ("env", "headers"):
                    values = conf.get(field)
                    if not values or not isinstance(values, dict):
                        continue
                    plaintext = {
                        key: value for key, value in values.items()
                        if not str(value).startswith(credentials.PROTECTED_PREFIXES)
                    }
                    if not plaintext:
                        continue
                    values.update(_encrypt_env_values(plaintext))
                    changed = True
                if not changed:
                    return
                self._save_config_locked()
        except Exception as exc:
            logging.getLogger(__name__).warning("MCP 服务 %s env/headers 加密回写失败: %s", name, exc)

    async def _cancel_pending_connections(self) -> None:
        try:
            for task in asyncio.all_tasks(self.loop):
                if task.done():
                    continue
                coro_name = getattr(task.get_coro(), "__name__", "")
                if coro_name in ("_connect_all", "_connect_server"):
                    task.cancel()
        except Exception:
            pass

    async def _connect_all(self):
        servers = self.config.get("mcpServers", {})
        names = []
        tasks = []
        for name, conf in servers.items():
            # 支持 enabled 字段：显式 false 时跳过连接，配置保留方便随时启用
            # 未设置 enabled 或 enabled=true 都按启用处理（向后兼容旧配置）
            if isinstance(conf, dict) and conf.get("enabled", True) is False:
                _emit_status(f"\n[MCP] 跳过已禁用的服务: {name}")
                continue
            names.append(name)
            tasks.append(self._connect_server(name, conf))
        if tasks:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            failed = [
                name for name, result in zip(names, results)
                if result is None or isinstance(result, Exception)
            ]
            if failed:
                logging.getLogger(__name__).warning(
                    "MCP 连接失败的服务: %s", ", ".join(failed)
                )

    def get_schemas(self):
        """返回当前已就绪的 MCP 工具 schema（按工具名排序），不阻塞等待连接完成。

        首次访问时惰性触发连接（或空配置占位 future），但不等待连接结果，
        避免阻塞主流程；连接成功后 tool_schemas 会自动更新。
        排序返回：各 server 连接完成的先后顺序随网络波动，排序保证 tools 列表
        跨轮次逐字节稳定，这是 DeepSeek/Kimi 前缀缓存命中的前提。
        """
        if self._closed:
            return []
        with self._connect_lock:
            self._maybe_start_connection()
        return sorted(
            self.tool_schemas,
            key=lambda s: s.get("function", {}).get("name", ""),
        )

    def get_schema(self, tool_name):
        with self._connect_lock:
            for schema in self.tool_schemas:
                if schema.get("function", {}).get("name") == tool_name:
                    return schema
        return None

    async def _call_tool_async(self, tool_name, arguments):
        server_name = self.server_of_tool.get(tool_name)
        if not server_name or server_name not in self.servers:
            return f"MCP 工具 {tool_name} 不存在或服务未连接"

        session = self.servers[server_name]["session"]
        original_tool_name = tool_name[len(server_name)+2:]

        try:
            result = await asyncio.wait_for(
                session.call_tool(original_tool_name, arguments),
                timeout=CALL_TOOL_TIMEOUT,
            )
            if result.isError:
                return f"🚨 MCP 工具执行错误: {result.content}"
            text_outputs = []
            for content in result.content:
                if content.type == "text":
                    text_outputs.append(content.text)
                else:
                    text_outputs.append(str(content))
            return "\n".join(text_outputs)
        except Exception as e:
            return f"🚨 MCP 工具调用异常: {_redact_text(e)}"

    def call_tool_sync(self, tool_name, arguments):
        """提供给同步框架调用的阻塞方法"""
        if not self._ensure_connected():
            return "MCP 管理器已关闭或连接失败"
        future = asyncio.run_coroutine_threadsafe(self._call_tool_async(tool_name, arguments), self.loop)
        try:
            return future.result(timeout=CALL_TOOL_TIMEOUT + 5)
        except (TimeoutError, asyncio.CancelledError, concurrent.futures.CancelledError):
            # 超时/取消不能抛给调用线程：按契约返回友好错误文本，
            # 并尽力取消事件循环中的底层调用，避免挂起协程泄漏
            try:
                future.cancel()
            except Exception:
                pass
            return f"🚨 MCP 工具调用超时（>{CALL_TOOL_TIMEOUT + 5}s），已尝试取消，请稍后重试或 /mcp reconnect"

    async def _close_all(self):
        for name, entry in list(self.servers.items()):
            try:
                await entry["stack"].aclose()
            except Exception:
                pass
        self.servers.clear()

    def reconnect(self):
        if self._closed:
            return False, "MCP 管理器已关闭（进程退出中）"
        try:
            try:
                if not self.loop.is_closed():
                    future = asyncio.run_coroutine_threadsafe(self._close_all(), self.loop)
                    future.result(timeout=10)
            except Exception as e:
                _emit_status(f"\n[MCP] 重连-关闭旧连接失败（继续重置）: {_redact_text(e)}")
            with self._connect_lock:
                self.tool_schemas = []
                self.server_of_tool = {}
                self.servers = {}
                self.server_errors = {}
                self._connect_future = None
                self._connect_future_is_placeholder = False
            self._ensure_connected()
            return True, "已清空旧连接并重新发起连接，下次调用 MCP 工具时生效"
        except Exception as e:
            return False, f"重连失败: {_redact_text(e)}"

    def _server_tool_count(self, name):
        prefix = f"{name}__"
        return sum(
            1 for s in self.tool_schemas
            if str(s.get("function", {}).get("name", "")).startswith(prefix)
        )

    def _connect_failure_reason(self, name):
        """取该 server 最近一次连接失败原因，无记录时给出兜底文本。"""
        return self.server_errors.get(name) or "未知原因"

    def set_server_enabled(self, name, enabled):
        if self._closed:
            return False, "MCP 管理器已关闭（进程退出中）"
        try:
            with self._config_lock:
                self._load_config()
                servers = self.config.get("mcpServers", {})
                if name not in servers:
                    return False, f"未找到 MCP 服务: {name}（可用 /mcp status 查看已配置项）"
                if not isinstance(servers[name], dict):
                    return False, f"服务 {name} 的配置格式异常（应为对象）"
                servers[name]["enabled"] = bool(enabled)
                self._save_config_locked()
            ok, msg = self.reconnect()
            if not ok:
                return True, f"已更新 {name}.enabled={enabled}，但重连失败: {msg}"
            if not enabled:
                # 禁用后本就不该有连接，消息不得暗示连接成功
                return True, f"已禁用服务 {name}（配置保留，可随时重新启用）"
            if name in self.servers:
                return True, f"已启用服务 {name}（{self._server_tool_count(name)} 个工具）"
            return True, f"已启用 {name} 配置，但连接失败: {self._connect_failure_reason(name)}"
        except Exception as e:
            return False, f"更新失败: {_redact_text(e)}"

    def add_server(
        self, name, command=None, args=None, env=None, enabled=True, url=None, headers=None
    ):
        if self._closed:
            return False, "MCP 管理器已关闭（进程退出中）"
        if not name or not isinstance(name, str):
            return False, "server 名称不能为空"
        # 名称不得含 "__"：工具名形如 f"{server}__{tool}"，重连按前缀
        # f"{name}__" 幂等替换 schema——名为 "a__b" 的 server 会剥掉
        # server "a" 的 "b__*" 工具并把它们重路由到自己（本地配置内遮蔽）
        if "__" in name:
            return False, "server 名称不能包含双下划线（__，与工具名前缀分隔符冲突）"
        url_text = str(url or "").strip() if url is not None else ""
        is_remote = bool(url_text)
        if is_remote:
            remote_ok, remote_error = _validate_mcp_remote(url_text, headers)
            if not remote_ok:
                return False, remote_error
            clean_headers = (
                {str(key).strip(): str(value) for key, value in headers.items()}
                if headers else None
            )
        else:
            if not command or not isinstance(command, str):
                return False, "command 不能为空（远程 HTTP 服务请传 url）"
            if args is None:
                args = []
            if not isinstance(args, list):
                return False, "args 必须是数组（如 [\"-y\", \"firecrawl-mcp\"]）"
            if env is not None and not isinstance(env, dict):
                return False, "env 必须是字典或 null"
            launch_ok, launch_error = _validate_mcp_launch(command, env)
            if not launch_ok:
                return False, launch_error
        try:
            with self._config_lock:
                self._load_config()
                servers = self.config.setdefault("mcpServers", {})
                if name in servers:
                    return False, f"已存在同名服务: {name}（如需更新请先 /mcp remove {name}）"
                if is_remote:
                    servers[name] = {"enabled": bool(enabled), "url": url_text}
                    if clean_headers:
                        # 请求头（Authorization 等）与 env 同等对待：写盘前加密
                        servers[name]["headers"] = _encrypt_env_values(clean_headers)
                else:
                    servers[name] = {
                        "enabled": bool(enabled),
                        "command": command,
                        "args": args,
                    }
                    if env:
                        # env 值（API Key 等）写盘前用 credentials 模块加密，
                        # 避免与 config.json 的加密策略不对称、明文落盘
                        servers[name]["env"] = _encrypt_env_values(env)
                self._save_config_locked()
            ok, msg = self.reconnect()
            if not ok:
                return True, f"已写入 {name} 配置，但重连失败: {msg}"
            if name in self.servers:
                return True, f"已新增服务 {name}（{self._server_tool_count(name)} 个工具）"
            return True, f"已写入 {name} 配置，但连接失败: {self._connect_failure_reason(name)}"
        except Exception as e:
            return False, f"新增失败: {_redact_text(e)}"

    def install_builtin_server(self, preset_id, api_key=None):
        """启用一个内置 MCP 预设（写盘 + 重连）。需要 API Key 时缺失会明确拒绝。"""
        from core.mcp_builtins import build_builtin_server_config, get_builtin_preset

        preset = get_builtin_preset(preset_id)
        if preset is None:
            return False, f"未知的内置 MCP 服务: {preset_id}"
        try:
            url, headers = build_builtin_server_config(preset, api_key)
        except ValueError as error:
            return False, str(error)
        return self.add_server(
            preset["id"], None, None, enabled=True, url=url, headers=headers or None
        )

    def remove_server(self, name):
        if self._closed:
            return False, "MCP 管理器已关闭（进程退出中）"
        if not name:
            return False, "server 名称不能为空"
        try:
            with self._config_lock:
                self._load_config()
                servers = self.config.get("mcpServers", {})
                if name not in servers:
                    return False, f"未找到 MCP 服务: {name}"
                del servers[name]
                self._save_config_locked()
            ok, msg = self.reconnect()
            if not ok:
                return True, f"已删除 {name}，但重连失败: {msg}"
            return True, f"已删除服务 {name}（已从 mcp.json 移除配置）"
        except Exception as e:
            return False, f"删除失败: {_redact_text(e)}"

    def list_servers(self):
        try:
            with self._config_lock:
                self._load_config()
                servers = dict(self.config.get("mcpServers", {}))
            result = []
            for name, conf in servers.items():
                if not isinstance(conf, dict):
                    continue
                url = conf.get("url")
                is_remote = isinstance(url, str) and url.strip() != ""
                item = {
                    "name": name,
                    "enabled": conf.get("enabled", True) is not False,
                    "transport": "http" if is_remote else "stdio",
                    "command": conf.get("command", ""),
                    "args": _redact_arguments(conf.get("args", [])),
                    "url": _redact_argument(url.strip()) if is_remote else "",
                    "connected": name in self.servers,
                    "last_error": self.server_errors.get(name),
                }
                for field in ("env", "headers"):
                    values = conf.get(field)
                    if values and isinstance(values, dict):
                        item[field] = {
                            key: _redact_secret(value) for key, value in values.items()
                        }
                        # 加密失败的值按明文落盘（_encrypt_env_values 的可用性优先
                        # 降级）：状态里显式标出，让 /mcp 的用户能发现该 server
                        # 的 env/headers 未加密，而不是只藏在日志里
                        plaintext_keys = [
                            key
                            for key, value in values.items()
                            if not str(value or "").startswith(credentials.PROTECTED_PREFIXES)
                        ]
                        if plaintext_keys:
                            item[f"{field}_plaintext"] = plaintext_keys
                    else:
                        item[field] = None
                result.append(item)
            return json.dumps(result, ensure_ascii=False, indent=2)
        except Exception as e:
            return json.dumps({"error": _redact_text(e)}, ensure_ascii=False)

    def close(self):
        with self._connect_lock:
            if self._closed:
                return
            self._closed = True
            future = self._connect_future
        try:
            if future is not None and not future.done():
                future.cancel()
            if not self.loop.is_closed():
                close_future = asyncio.run_coroutine_threadsafe(self._close_all(), self.loop)
                close_future.result(timeout=5)
        except Exception:
            pass
        try:
            if not self.loop.is_closed():
                self.loop.call_soon_threadsafe(self.loop.stop)
            if threading.current_thread() is not self.thread:
                self.thread.join(timeout=5)
            if not self.thread.is_alive():
                if not self.loop.is_closed():
                    self.loop.close()
            else:
                # 线程未在超时内退出：尽力强制关闭兜底，并记日志而不是静默泄漏事件循环
                logging.getLogger(__name__).warning(
                    "MCP 事件循环线程未在超时内退出，事件循环可能泄漏"
                )
                try:
                    if not self.loop.is_closed():
                        self.loop.close()
                except Exception:
                    pass
        except Exception:
            pass

mcp_manager = MCPManager()
atexit.register(mcp_manager.close)
