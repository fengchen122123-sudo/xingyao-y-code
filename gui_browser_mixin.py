from __future__ import annotations

import inspect
import logging
import sys
import threading
import uuid
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_RECT_KEYS = ("x", "y", "width", "height")

# 「这个会话还没有属于自己的页面」时代替显示的空白地址：原生控件里若还停着
# 上一个会话的网页，宁可先换成一页白纸，也不能让它在别的会话的面板里出现。
_BLANK_PAGE = "about:blank"

# 实例级控制器创建锁的模块级 guard：锁本身的创建也要防竞态——否则并发首调
# 可能各持一把锁、双检被绕过、各建一个控制器（后建者覆盖缓存引用，先建的
# 原生控件失去引用残留主窗体）。该 guard 只用于创建实例锁，绝不嵌套持有。
_LOCK_CREATION_GUARD = threading.Lock()


class BrowserBridgeMixin:
    """为 ApiBridge 提供 browser_pane_* 系列桥方法。"""

    def _browser_controller(self) -> Optional[object]:
        ctrl = getattr(self, "_embedded_browser", None)
        if ctrl is not None:
            return ctrl
        if sys.platform != "win32":
            return None
        if self._is_headless_separated_mode():
            return None
        lock = getattr(self, "_embedded_browser_lock", None)
        if lock is None:
            # 锁的创建也要防竞态：否则并发首调可能各持一把锁、双检被绕过。
            with _LOCK_CREATION_GUARD:
                lock = getattr(self, "_embedded_browser_lock", None)
                if lock is None:
                    lock = threading.Lock()
                    try:
                        self._embedded_browser_lock = lock
                    except Exception:
                        # 宿主实例禁止写属性（非常规）：退回模块级 guard 当创建
                        # 锁——同样串行化创建，且无嵌套持锁、不引入死锁。
                        lock = _LOCK_CREATION_GUARD
        with lock:
            ctrl = getattr(self, "_embedded_browser", None)
            if ctrl is not None:
                return ctrl

            def _on_state(state: Dict[str, Any]) -> None:
                try:
                    # 状态事件必须带归属会话：前端只认领「当前查看会话」的状态，
                    # 否则后台会话的导航/标题/加载态会污染用户正在看的另一个会话。
                    payload = dict(state or {})
                    source_tab_id = str(payload.pop("source_tab_id", "") or "").strip()
                    source_state = payload.pop("source_state", None)
                    tab_owners = self._browser_pane_tab_owners()
                    raw_tabs = payload.get("tabs")
                    if isinstance(raw_tabs, list):
                        for item in raw_tabs:
                            if not isinstance(item, dict):
                                continue
                            tid = str(item.get("tab_id") or "").strip()
                            t_owner = tab_owners.get(tid, "")
                            t_url = str(item.get("url") or "")
                            if t_owner and t_url and t_url.lower() != _BLANK_PAGE:
                                self._browser_pane_urls()[t_owner] = t_url

                    active_tab_id = str(payload.get("tab_id") or "").strip()
                    if source_tab_id and source_tab_id in tab_owners:
                        source_owner = tab_owners[source_tab_id]
                        if active_tab_id and source_tab_id != active_tab_id:
                            # 后台/非活动标签的状态变化：单独按其归属会话推送，
                            # 绝不把当前前台标签的状态误标给后台会话，也不把后台
                            # 标签的导航泄漏到前台会话。
                            bg_src = source_state if isinstance(source_state, dict) else {}
                            bg_payload: Dict[str, Any] = {
                                "url": str(bg_src.get("url") or ""),
                                "title": str(bg_src.get("title") or ""),
                                "can_go_back": bool(bg_src.get("can_go_back")),
                                "can_go_forward": bool(bg_src.get("can_go_forward")),
                                "loading": bool(bg_src.get("loading")),
                                "ready": bool(bg_src.get("ready")),
                                "visible": bool(bg_src.get("visible")),
                                "phase": str(bg_src.get("phase") or "hidden"),
                                "surface_generation": int(bg_src.get("surface_generation") or 0),
                                "tab_id": source_tab_id,
                                "session_name": source_owner,
                            }
                            if isinstance(raw_tabs, list):
                                bg_payload["tabs"] = [
                                    item
                                    for item in raw_tabs
                                    if isinstance(item, dict)
                                    and tab_owners.get(str(item.get("tab_id") or "").strip(), "") == source_owner
                                ]
                            bg_url = bg_payload["url"]
                            if bg_url and bg_url.lower() != _BLANK_PAGE:
                                self._browser_pane_urls()[source_owner] = bg_url
                            self.emit_event("embedded_browser", bg_payload)
                            return
                        if isinstance(raw_tabs, list):
                            payload["tabs"] = [
                                item
                                for item in raw_tabs
                                if isinstance(item, dict)
                                and tab_owners.get(str(item.get("tab_id") or "").strip(), source_owner) == source_owner
                            ]
                        url = str(payload.get("url") or "")
                        if url and url.lower() != _BLANK_PAGE:
                            self._browser_pane_urls()[source_owner] = url
                        payload["session_name"] = source_owner
                        self.emit_event("embedded_browser", payload)
                        return

                    if active_tab_id and active_tab_id in tab_owners:
                        active_owner = tab_owners[active_tab_id]
                        if isinstance(raw_tabs, list):
                            payload["tabs"] = [
                                item
                                for item in raw_tabs
                                if isinstance(item, dict)
                                and tab_owners.get(str(item.get("tab_id") or "").strip(), active_owner) == active_owner
                            ]
                        url = str(payload.get("url") or "")
                        if url and url.lower() != _BLANK_PAGE:
                            self._browser_pane_urls()[active_owner] = url
                        payload["session_name"] = active_owner
                        self.emit_event("embedded_browser", payload)
                        return

                    content = self._browser_pane_content_session()
                    if content:
                        # 快照描述的是「控件里这一页」，归属必须是这一页的会话，
                        # 而不是发射这一刻的控件占用者：状态推送是 150ms 节流的
                        # 尾随补发，切会话那一瞬间到达的旧快照若按占用者打标，
                        # A 会话的页面地址会被当成 B 会话的状态写进 B 的界面。
                        url = str(payload.get("url") or "")
                        if url:
                            self._browser_pane_urls()[content] = url
                        payload["session_name"] = content
                    else:
                        payload["session_name"] = self._browser_pane_owner()
                    self.emit_event("embedded_browser", payload)
                except Exception:
                    logger.debug("推送内嵌浏览器状态失败", exc_info=True)

            gw = getattr(self, "_local_gateway", None)
            if (
                getattr(self, "_window", None) is None
                and gw is not None
                and callable(getattr(gw, "supports_shell_browser", None))
                and gw.supports_shell_browser()
                and callable(getattr(gw, "get_shell_browser_proxy", None))
            ):
                ctrl = gw.get_shell_browser_proxy(
                    on_state=_on_state,
                    on_disconnect=lambda: self._browser_pane_mark_content(""),
                )
                try:
                    self._embedded_browser = ctrl
                except Exception:
                    pass
                return ctrl

            try:
                import importlib

                # 用 importlib 取模块：尊重 sys.modules 里的替换（测试注入/模块替身），
                # 不受 ``from core import embedded_browser`` 的包属性缓存影响。
                _embedded_browser_mod = importlib.import_module("core.embedded_browser")
            except Exception:
                logger.warning("内嵌浏览器模块加载失败", exc_info=True)
                return None

            def _get_form():
                try:
                    import webview.platforms.winforms as wf

                    uid = getattr(getattr(self, "_window", None), "uid", None) or "master"
                    return wf.BrowserView.instances.get(uid)
                except Exception:
                    logger.debug("获取主窗体失败", exc_info=True)
                    return None

            try:
                # 多标签协调器优先；宿主模块裁剪/测试替身只提供单控制器时回退
                tabs_cls = getattr(_embedded_browser_mod, "EmbeddedBrowserTabs", None)
                controller_cls = getattr(_embedded_browser_mod, "EmbeddedBrowserController", None)
                if tabs_cls is not None and controller_cls is not None:
                    def _controller_factory(cb, gf, _cls=controller_cls):
                        return _cls(on_state=cb, get_form=gf)

                    # 预检一次控制器构造：构造失败（缺 WebView2 运行时等）按旧行为
                    # 立刻判不支持，不拖到首次 open 才暴露。
                    _controller_factory(lambda _state: None, _get_form)
                    ctrl = tabs_cls(
                        on_state=_on_state,
                        get_form=_get_form,
                        controller_factory=_controller_factory,
                    )
                elif controller_cls is not None:
                    ctrl = controller_cls(on_state=_on_state, get_form=_get_form)
                else:
                    logger.warning("内嵌浏览器模块缺少控制器实现")
                    return None
            except Exception:
                logger.warning("内嵌浏览器控制器创建失败", exc_info=True)
                return None
            try:
                self._embedded_browser = ctrl
            except Exception:
                pass
            try:
                release = ctrl.shutdown
                ctrl.shutdown = lambda: self._release_browser_controller(ctrl, release)
            except Exception:
                logger.debug("挂接内嵌浏览器释放钩子失败", exc_info=True)
            return ctrl

    def _release_browser_controller(self, ctrl, shutdown) -> Dict[str, Any]:
        try:
            result = shutdown()
        except Exception as exc:
            logger.exception("释放内嵌浏览器控制器失败")
            logger.warning(
                "释放失败，保留控制器引用（残留控件仍挂主窗体，避免下次 open 叠加新控件）"
            )
            return {"ok": False, "error": str(exc)}
        if isinstance(result, dict) and result.get("ok"):
            if getattr(self, "_embedded_browser", None) is ctrl:
                self._embedded_browser = None
            self._browser_pane_mark_content("")
        else:
            logger.warning(
                "释放失败（%s），保留控制器引用（残留控件仍挂主窗体，避免下次 open 叠加新控件）",
                result,
            )
        return result

    @staticmethod
    def _valid_rect(rect: Any) -> bool:
        if not isinstance(rect, dict):
            return False
        return all(key in rect for key in _RECT_KEYS)

    def _is_headless_separated_mode(self) -> bool:
        if (
            getattr(self, "_window", None) is not None
            or getattr(self, "_embedded_browser", None) is not None
        ):
            return False
        gw = getattr(self, "_local_gateway", None)
        if gw is None:
            return False
        supports_fn = getattr(gw, "supports_shell_browser", None)
        if callable(supports_fn) and supports_fn():
            return False
        return True

    def _use_controller(self):
        if sys.platform != "win32" or self._is_headless_separated_mode():
            return None, {"ok": False, "error": "unsupported_platform"}
        ctrl = self._browser_controller()
        if ctrl is None:
            return None, {"ok": False, "error": "unsupported_platform"}
        return ctrl, None

    @staticmethod
    def _is_tokenrhythm_url(url: str) -> bool:
        try:
            host = urlparse(url or "").hostname or ""
        except Exception:
            return False
        host = host.lower()
        return host == "tokenrhythm.studio" or host.endswith(".tokenrhythm.studio")

    def _inject_tokenrhythm_session(self, ctrl, url: str) -> None:
        """打开官方控制台前，把已登录会话 cookie 灌进内嵌 WebView2 免二次登录。

        失败绝不影响导航：这里只记 debug 日志，不抛异常、不改返回值。
        安全：绝不打印 cookie 的 name/value。
        """
        if ctrl is None or not self._is_tokenrhythm_url(url):
            return
        try:
            from core import tokenrhythm_auth

            cookies = tokenrhythm_auth.export_session_cookies()
            if cookies:
                ctrl.set_session_cookies(cookies, domain="tokenrhythm.studio")
        except Exception:
            # 免登录是增强项：任何失败都只记 debug，不干扰导航本身。
            logger.debug("注入基元律动会话 cookie 失败", exc_info=True)

    def _browser_pane_session_aliases(self) -> Dict[str, str]:
        """会话改名别名表（old_name -> new_name）：回合运行期间若发生自动重命名，
        worker 线程里绑定的旧会话名在调用 browser_pane_* 时仍能自动路由到新会话名。"""
        aliases = getattr(self, "_browser_pane_session_alias_map", None)
        if not isinstance(aliases, dict):
            aliases = {}
            self._browser_pane_session_alias_map = aliases
        return aliases

    def _resolve_browser_pane_session_name(self, name: str) -> str:
        cur = str(name or "").strip()
        if not cur:
            return ""
        aliases = self._browser_pane_session_aliases()
        seen: set[str] = set()
        while cur in aliases and cur not in seen:
            seen.add(cur)
            nxt = str(aliases.get(cur) or "").strip()
            if not nxt or nxt == cur:
                break
            cur = nxt
        return cur

    def _browser_pane_session(self, session_name: str = "") -> str:
        explicit = self._resolve_browser_pane_session_name(session_name)
        if explicit:
            return explicit
        return self._resolve_browser_pane_session_name(
            str(getattr(self, "_current_session", "") or "")
        )

    def _browser_pane_owner(self) -> str:
        return str(getattr(self, "_browser_pane_owner_session", "") or "")

    def _browser_pane_pending(self) -> Dict[str, Dict[str, Any]]:
        pending = getattr(self, "_browser_pane_pending_intents", None)
        if not isinstance(pending, dict):
            pending = {}
            self._browser_pane_pending_intents = pending
        return pending

    def _browser_pane_urls(self) -> Dict[str, str]:
        """每个会话最近一次加载的地址（会话级页面记账）。

        原生控件全进程唯一，同一时刻只能停一页，所以「页面内容属于谁」不能由
        「谁在占用控件」推断：切回某会话时它该看到自己上次那一页（或什么都没有），
        绝不能是别的会话留在控件里的页面。这张表就是那个依据。
        """
        urls = getattr(self, "_browser_pane_url_memory", None)
        if not isinstance(urls, dict):
            urls = {}
            self._browser_pane_url_memory = urls
        return urls

    def _browser_pane_content_session(self) -> str:
        return str(getattr(self, "_browser_pane_content_owner", "") or "")

    def _browser_pane_mark_content(self, session_name: str) -> None:
        self._browser_pane_content_owner = str(session_name or "")

    def _browser_pane_tab_owners(self) -> Dict[str, str]:
        """标签 id -> 归属会话名（多标签跨会话隔离依据）。"""
        owners = getattr(self, "_browser_pane_tab_owner_map", None)
        if not isinstance(owners, dict):
            owners = {}
            self._browser_pane_tab_owner_map = owners
        return owners

    def _browser_pane_session_tabs(self) -> Dict[str, str]:
        """会话名 -> 最近活动/自动化绑定的标签 id。"""
        mapping = getattr(self, "_browser_pane_session_tab_map", None)
        if not isinstance(mapping, dict):
            mapping = {}
            self._browser_pane_session_tab_map = mapping
        return mapping

    def _browser_pane_bind_tab(self, tab_id: str, session_name: str) -> None:
        tid = str(tab_id or "").strip()
        sess = str(session_name or "").strip()
        if not tid or not sess:
            return
        self._browser_pane_tab_owners()[tid] = sess
        self._browser_pane_session_tabs()[sess] = tid

    def embedded_browser_session_tab_id(self, session_name: str = "") -> str:
        sess = str(session_name or "").strip()
        if not sess:
            return ""
        return str(self._browser_pane_session_tabs().get(sess) or "")

    def migrate_browser_pane_session(self, old_name: str, new_name: str) -> None:
        """会话改名时同步迁移浏览器面板/标签归属，避免改名后状态与视图失配。"""
        old = str(old_name or "").strip()
        new = str(new_name or "").strip()
        if not old or not new or old == new:
            return
        aliases = self._browser_pane_session_aliases()
        # 避免改回旧名形成环，同时把历史指向 old 的链压缩到 new
        aliases.pop(new, None)
        for k, v in list(aliases.items()):
            if v == old:
                aliases[k] = new
        aliases[old] = new
        if self._browser_pane_owner() == old:
            self._browser_pane_owner_session = new
        if self._browser_pane_content_session() == old:
            self._browser_pane_mark_content(new)
        urls = self._browser_pane_urls()
        if old in urls:
            old_url = urls.pop(old)
            if new not in urls and old_url:
                urls[new] = old_url
        pending = self._browser_pane_pending()
        if old in pending:
            old_pending = pending.pop(old)
            if new not in pending:
                pending[new] = old_pending
        tab_owners = self._browser_pane_tab_owners()
        for tid, owner in list(tab_owners.items()):
            if owner == old:
                tab_owners[tid] = new
        sess_tabs = self._browser_pane_session_tabs()
        if old in sess_tabs:
            old_tid = sess_tabs.pop(old)
            if new not in sess_tabs and old_tid:
                sess_tabs[new] = old_tid

    def _browser_pane_is_foreground(self, session_name: str) -> bool:
        """是否就是 UI 当前查看的会话；空值按前台处理（兼容旧前端）。"""
        current = str(getattr(self, "_current_session", "") or "")
        target = str(session_name or "").strip()
        if not target or not current:
            return True
        return target == current

    def _browser_pane_defer(self, session_name: str, url: str) -> Dict[str, Any]:
        target = str(session_name or "").strip() or str(
            getattr(self, "_current_session", "") or ""
        )
        self._browser_pane_pending()[target] = {"url": str(url or "")}
        try:
            self.emit_event(
                "embedded_browser_assigned",
                {"session_name": target, "url": str(url or "")},
            )
        except Exception:
            logger.debug("推送内嵌浏览器归属事件失败", exc_info=True)
        return {"ok": True, "deferred": True, "session_name": target}

    @staticmethod
    def _accepts_kwarg(method: Any, name: str) -> bool:
        try:
            sig = inspect.signature(method)
        except (TypeError, ValueError):
            return False
        if name in sig.parameters:
            return True
        return any(
            param.kind == inspect.Parameter.VAR_KEYWORD
            for param in sig.parameters.values()
        )

    @staticmethod
    def _accepts_surface_generation(method: Any) -> bool:
        return BrowserBridgeMixin._accepts_kwarg(method, "surface_generation")

    def _call_surface_op(
        self,
        method: Any,
        *args: Any,
        surface_generation: Optional[int] = None,
        tab_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {}
        if surface_generation is not None and self._accepts_kwarg(method, "surface_generation"):
            kwargs["surface_generation"] = surface_generation
        if tab_id and self._accepts_kwarg(method, "tab_id"):
            kwargs["tab_id"] = tab_id
        return method(*args, **kwargs)

    def browser_pane_open(
        self,
        rect: Dict[str, Any],
        url: str = "",
        zoom: float = 1.0,
        session_name: str = "",
        surface_generation: Optional[int] = None,
        tab_id: str = "",
    ) -> Dict[str, Any]:
        try:
            target = self._browser_pane_session(session_name)
            if not self._browser_pane_is_foreground(target):
                return self._browser_pane_defer(target, url)
            if not self._valid_rect(rect):
                return {"ok": False, "error": "invalid_rect"}
            ctrl, error = self._use_controller()
            if error is not None:
                return error
            self._browser_pane_owner_session = target
            tab_key = str(tab_id or "").strip()
            page = str(url or "").strip()
            if not page and not tab_key:
                # 空 url = 前端只要求「把原生表面摆到这块矩形上」；该显示哪一页
                # 由会话级页面记账决定。控件里若还停着**别的会话**的页面，绝不
                # 能就这么显示出来（那正是「A 会话打开的内容出现在 B 会话」的
                # 最后一环）：优先恢复本会话自己上次的地址，没有就退到空白页。
                content = self._browser_pane_content_session()
                if content and content != target:
                    page = self._browser_pane_urls().get(target, "") or _BLANK_PAGE
            self._inject_tokenrhythm_session(ctrl, page)
            result = self._call_surface_op(
                ctrl.open,
                rect,
                page,
                zoom,
                surface_generation=surface_generation,
                tab_id=tab_key or None,
            )
            if isinstance(result, dict) and result.get("ok"):
                if tab_key:
                    # 多标签：状态事件按标签归属会话推送（标签 id 全局唯一，不跨会话复用）
                    self._browser_pane_bind_tab(tab_key, target)
                    self._browser_pane_mark_content(target)
                    state = result.get("state") if isinstance(result.get("state"), dict) else {}
                    url_now = str(state.get("url") or "")
                    if url_now and url_now.lower() != "about:blank":
                        self._browser_pane_urls()[target] = url_now
                elif page:
                    self._browser_pane_mark_content(target)
                    if page != _BLANK_PAGE:
                        self._browser_pane_urls()[target] = page
            return result
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def browser_pane_tab_close(
        self, tab_id: str = "", session_name: str = ""
    ) -> Dict[str, Any]:
        """关闭一个浏览器标签（丢弃其 WebView2 控件）。"""
        try:
            if not self._browser_pane_is_foreground(self._browser_pane_session(session_name)):
                return {"ok": False, "error": "not_visible"}
            tid = str(tab_id or "").strip()
            if tid:
                owner = self._browser_pane_tab_owners().pop(tid, "")
                if owner and self._browser_pane_session_tabs().get(owner) == tid:
                    self._browser_pane_session_tabs().pop(owner, None)
            ctrl = getattr(self, "_embedded_browser", None)
            if ctrl is None or not callable(getattr(ctrl, "tab_close", None)):
                return {"ok": True}
            return ctrl.tab_close(str(tab_id or ""))
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def browser_pane_tab_activate(
        self, tab_id: str = "", session_name: str = ""
    ) -> Dict[str, Any]:
        """切换活动浏览器标签（收起上一标签控件）。"""
        try:
            target = self._browser_pane_session(session_name)
            if not self._browser_pane_is_foreground(target):
                return {"ok": False, "error": "not_visible"}
            tid = str(tab_id or "").strip()
            if tid and target:
                self._browser_pane_bind_tab(tid, target)
            ctrl = getattr(self, "_embedded_browser", None)
            if ctrl is None or not callable(getattr(ctrl, "tab_activate", None)):
                return {"ok": True}
            return ctrl.tab_activate(str(tab_id or ""))
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def browser_pane_assign(self, url: str = "", session_name: str = "") -> Dict[str, Any]:
        try:
            return self._browser_pane_defer(self._browser_pane_session(session_name), url)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def browser_pane_set_active_session(self, session_name: str = "") -> Dict[str, Any]:
        """前端切会话时通知：把原生控件归属切到该会话并回放它的待加载 URL。"""
        try:
            target = str(session_name or "").strip() or str(
                getattr(self, "_current_session", "") or ""
            )
            prev_owner = self._browser_pane_owner()
            content = self._browser_pane_content_session()
            self._browser_pane_owner_session = target
            item = self._browser_pane_pending().pop(target, None)
            ctrl = getattr(self, "_embedded_browser", None)
            active_tab_id = str(getattr(ctrl, "_active_id", "") or "").strip() if ctrl is not None else ""
            active_tab_owner = self._browser_pane_tab_owners().get(active_tab_id, "") if active_tab_id else ""
            if item and item.get("url"):
                # 目标会话有待回放页面时，先收起当前仍显示着其它会话内容的控件，
                # 避免回放加载落地前旧会话画面残留在新会话窗口上。
                if (
                    ctrl is not None
                    and bool(getattr(ctrl, "_visible", False))
                    and (
                        (active_tab_owner and active_tab_owner != target)
                        or (content and content != target)
                        or (prev_owner and prev_owner != target)
                    )
                ):
                    try:
                        ctrl.hide()
                    except Exception:
                        logger.debug("切换会话回放前收起旧内嵌浏览器失败", exc_info=True)
                try:
                    self.emit_event(
                        "embedded_browser_activation",
                        {"session_name": target, "url": str(item["url"])},
                    )
                except Exception:
                    logger.debug("推送内嵌浏览器激活事件失败", exc_info=True)
            elif item is None:
                # 目标会话没有待显示页面：收起仍挂着旧会话内容的原生控件。
                # 前端切会话时通常已随组件卸载 hide，这里只作跨端兜底；
                # 若当前控件已由目标会话在前台正常打开且内容归属目标会话，避免竞态误收起。
                tab_matches = not active_tab_owner or active_tab_owner == target
                already_showing_target = (
                    prev_owner == target
                    and content == target
                    and tab_matches
                    and bool(getattr(ctrl, "_visible", False))
                )
                if ctrl is not None and not already_showing_target:
                    try:
                        ctrl.hide()
                    except Exception:
                        logger.debug("切换会话时收起内嵌浏览器失败", exc_info=True)
            return {"ok": True, "session_name": target, "activated": bool(item)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def browser_pane_set_bounds(
        self,
        rect: Dict[str, Any],
        zoom: float = 1.0,
        session_name: str = "",
        surface_generation: Optional[int] = None,
    ) -> Dict[str, Any]:
        try:
            if not self._browser_pane_is_foreground(
                self._browser_pane_session(session_name)
            ):
                return {"ok": False, "error": "not_visible"}
            if not self._valid_rect(rect):
                return {"ok": False, "error": "invalid_rect"}
            if sys.platform != "win32":
                return {"ok": False, "error": "unsupported_platform"}
            ctrl = getattr(self, "_embedded_browser", None)
            if ctrl is None:
                return {"ok": False, "error": "not_open"}
            return self._call_surface_op(
                ctrl.set_bounds, rect, zoom, surface_generation=surface_generation
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def browser_pane_navigate(self, url: str, session_name: str = "") -> Dict[str, Any]:
        try:
            target = self._browser_pane_session(session_name)
            if not self._browser_pane_is_foreground(target):
                return self._browser_pane_defer(target, url)
            ctrl, error = self._use_controller()
            if error is not None:
                return error
            self._inject_tokenrhythm_session(ctrl, url)
            result = ctrl.navigate(url)
            if isinstance(result, dict) and result.get("ok") and not result.get("deferred"):
                self._browser_pane_owner_session = target
                self._browser_pane_mark_content(target)
                page = str(url or "").strip()
                if page:
                    self._browser_pane_urls()[target] = page
            return result
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def browser_pane_back(self, session_name: str = "") -> Dict[str, Any]:
        try:
            if not self._browser_pane_is_foreground(
                self._browser_pane_session(session_name)
            ):
                return {"ok": False, "error": "not_visible"}
            ctrl, error = self._use_controller()
            if error is not None:
                return error
            return ctrl.back()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def browser_pane_forward(self, session_name: str = "") -> Dict[str, Any]:
        try:
            if not self._browser_pane_is_foreground(
                self._browser_pane_session(session_name)
            ):
                return {"ok": False, "error": "not_visible"}
            ctrl, error = self._use_controller()
            if error is not None:
                return error
            return ctrl.forward()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def browser_pane_reload(self, session_name: str = "") -> Dict[str, Any]:
        try:
            if not self._browser_pane_is_foreground(
                self._browser_pane_session(session_name)
            ):
                return {"ok": False, "error": "not_visible"}
            ctrl, error = self._use_controller()
            if error is not None:
                return error
            return ctrl.reload()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def browser_pane_stop(self, session_name: str = "") -> Dict[str, Any]:
        try:
            if not self._browser_pane_is_foreground(
                self._browser_pane_session(session_name)
            ):
                return {"ok": False, "error": "not_visible"}
            ctrl, error = self._use_controller()
            if error is not None:
                return error
            return ctrl.stop()
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def browser_pane_hide(
        self, session_name: str = "", surface_generation: Optional[int] = None
    ) -> Dict[str, Any]:
        try:
            if not self._browser_pane_is_foreground(
                self._browser_pane_session(session_name)
            ):
                return {"ok": False, "error": "not_visible"}
            ctrl = getattr(self, "_embedded_browser", None)
            if ctrl is None:
                return {"ok": True}
            return self._call_surface_op(
                ctrl.hide, surface_generation=surface_generation
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def write_preview_page(self, html_text: str, source_path: str = "") -> Dict[str, Any]:
        try:
            from core.web_preview import write_preview_page as _write_preview_page

            path = _write_preview_page(html_text, source_path)
            return {"ok": True, "path": str(path)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def browser_pane_get_state(self, session_name: str = "") -> Dict[str, Any]:
        try:
            if self._is_headless_separated_mode():
                return {"ok": False, "error": "unsupported_platform"}
            ctrl = getattr(self, "_embedded_browser", None)
            if ctrl is None:
                return {"ok": True, "state": None}
            result = ctrl.get_state()
            if not isinstance(result, dict) or not result.get("ok"):
                return result
            state = result.get("state")
            if not isinstance(state, dict):
                return result
            # 校准口径与状态事件一致：快照描述的是「控件里这一页」，只能交给
            # 这一页所属的会话。别的会话来问（面板挂载/桥就绪时 calibrate）
            # 一律给 state=None，绝不把 A 会话的地址当成 B 会话的状态写进界面。
            target = self._browser_pane_session(session_name)
            tab_owners = self._browser_pane_tab_owners()
            active_tab_id = str(state.get("tab_id") or "").strip()
            active_tab_owner = tab_owners.get(active_tab_id, "") if active_tab_id else ""
            if active_tab_owner and target and active_tab_owner != target:
                return {"ok": True, "state": None}
            content = self._browser_pane_content_session()
            if not active_tab_owner and content and target and content != target:
                return {"ok": True, "state": None}
            snapshot = dict(state)
            owner_out = active_tab_owner or content or target
            if isinstance(snapshot.get("tabs"), list) and owner_out:
                snapshot["tabs"] = [
                    item
                    for item in snapshot["tabs"]
                    if isinstance(item, dict)
                    and tab_owners.get(str(item.get("tab_id") or "").strip(), owner_out) == owner_out
                ]
            snapshot["session_name"] = owner_out
            return {"ok": True, "state": snapshot}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _confirm_embedded_browser_recreate(
        self, session_name: str, current_url: str
    ) -> bool:
        from core.permission_broker import CANCELLED_RESULT, PermissionOption
        import core.permission_broker as pb_mod

        broker = pb_mod.permission_broker
        if not broker.has_prompt_handlers():
            return False
        owner_id = str(session_name or self._current_session_safe())
        req = broker.enqueue(
            function_name="embedded_browser_recreate",
            arguments={"url": str(current_url or "")[:240]},
            owner_id=owner_id,
            parent_turn_id=owner_id,
            source="embedded_browser",
            options=(
                PermissionOption("allow_once", "刷新当前页面并接管自动化"),
                PermissionOption("deny", "取消（保留当前页面）"),
            ),
        )
        try:
            choice = req.future.result(timeout=120.0)
        except Exception:
            broker.cancel_owner(owner_id)
            return False
        return choice != CANCELLED_RESULT and choice == 0

    def _current_session_safe(self) -> str:
        return str(getattr(self, "_current_session", "") or "")

    def embedded_browser_automation_endpoint(self, session_name: str = "") -> str:
        from core.computer.models import ComputerControlError
        from core.computer.settings import get_project_browser_viewport
        from core.workspace_context import get_workdir

        ctrl = self._browser_controller()
        if ctrl is None:
            raise ComputerControlError(
                "computer_embedded_unavailable",
                "内置浏览器仅在 Windows 桌面端 GUI 中可用；"
                "请在设置中把浏览器切换为 Edge 或 Chrome",
            )
        prepare_fn = ctrl.prepare_automation
        accepts_confirm = self._accepts_kwarg(prepare_fn, "confirm_recreate")
        accepts_tab_id = self._accepts_kwarg(prepare_fn, "tab_id")
        target_session = str(session_name or "").strip()
        target_tab_id = ""
        if accepts_tab_id and target_session:
            target_tab_id = self._browser_pane_session_tabs().get(target_session, "")
            if not target_tab_id:
                target_tab_id = f"auto-{uuid.uuid4().hex[:10]}"
                self._browser_pane_bind_tab(target_tab_id, target_session)
        prepare_kwargs: Dict[str, Any] = {}
        if accepts_confirm:
            prepare_kwargs["confirm_recreate"] = lambda url: self._confirm_embedded_browser_recreate(
                session_name, url
            )
        if accepts_tab_id and target_tab_id:
            prepare_kwargs["tab_id"] = target_tab_id
        result = prepare_fn(**prepare_kwargs) if prepare_kwargs else prepare_fn()
        if not result.get("ok"):
            if result.get("error") == "recreate_confirmation_required":
                raise ComputerControlError(
                    "computer_embedded_recreate_required",
                    str(result.get("msg") or "需要用户确认刷新内置浏览器后再接管自动化"),
                )
            raise ComputerControlError(
                "computer_embedded_unavailable",
                f"内置浏览器自动化准备失败：{result.get('error')}",
            )
        bound_tab_id = str(result.get("tab_id") or target_tab_id or "").strip()
        if bound_tab_id and target_session:
            self._browser_pane_bind_tab(bound_tab_id, target_session)
        if target_session:
            # 多标签模式下标签归属已按 tab_id 隔离：后台会话启动自动化时绝不覆盖
            # 当前前台会话的 _browser_pane_content_owner；仅前台或旧单控件时更新。
            if not bound_tab_id or self._browser_pane_is_foreground(target_session):
                self._browser_pane_mark_content(target_session)
        try:
            width, height = get_project_browser_viewport(get_workdir())
            event_payload: Dict[str, Any] = {
                "width": width,
                "height": height,
                "session_name": str(session_name or ""),
            }
            if bound_tab_id:
                event_payload["tab_id"] = bound_tab_id
            self.emit_event("embedded_browser_automation", event_payload)
        except Exception:
            logger.debug("推送内置浏览器自动化面板事件失败", exc_info=True)
        return str(result["endpoint"])

    def browser_pane_automation_endpoint(self, session_name: str = "") -> Dict[str, Any]:
        try:
            endpoint = self.embedded_browser_automation_endpoint(session_name)
        except Exception as exc:
            code = getattr(exc, "code", "")
            if isinstance(code, str) and code:
                return {"ok": False, "error": code, "message": str(exc)}
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "endpoint": endpoint}


def wire_embedded_browser_automation(api, *, set_default_browser: bool = True) -> None:
    """为电脑操控服务注册内置浏览器 CDP endpoint 提供者及视口变更监听。"""
    try:
        provider = getattr(api, "embedded_browser_automation_endpoint", None)
        if not callable(provider):
            return
        from core.computer.controller import get_computer_control_service
        from core.computer.settings import (
            register_browser_viewport_listener,
            set_process_default_browser,
        )

        if set_default_browser:
            set_process_default_browser("embedded")
        service = get_computer_control_service()
        service.set_embedded_endpoint_provider(provider)
        tab_id_provider = getattr(api, "embedded_browser_session_tab_id", None)
        if callable(tab_id_provider):
            service.set_embedded_tab_id_provider(tab_id_provider)

        def _on_browser_viewport_changed(_workdir, viewport):
            # 事件必须带发起会话：browser_set_viewport 由某个会话的回合调用，前端据此
            # 把浏览器页签开进该会话。
            try:
                from core import app_context

                session_name = (
                    app_context.get_thread_session()
                    or app_context.get_current_session()
                    or ""
                )
            except Exception:
                session_name = ""
            api.emit_event(
                "embedded_browser_automation",
                {
                    "width": viewport[0],
                    "height": viewport[1],
                    "session_name": session_name,
                },
            )

        register_browser_viewport_listener(_on_browser_viewport_changed)
    except Exception:
        logger.exception("接线内置浏览器自动化通道失败（保持外部浏览器可用）")
