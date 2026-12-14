from __future__ import annotations

import threading
import uuid
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Mapping


CANCELLED_RESULT = -1


class PermissionOptionKey(str, Enum):
    ALLOW_ONCE = "allow_once"
    DENY = "deny"
    ALLOW_TASK = "allow_task"
    ALLOW_PROJECT = "allow_project"
    ALLOW_TASK_SANDBOX = "allow_task_sandbox"


@dataclass(frozen=True)
class PermissionOption:
    key: str
    label: str


@dataclass
class _DecisionReceipt:
    """Internal per-request resolution receipt shared across broker and waiters."""

    source: str | None = None
    option_key: str | None = None
    cancelled: bool = False
    resolved: bool = False


@dataclass(frozen=True)
class PermissionRequest:
    request_id: str
    function_name: str
    arguments: Mapping[str, object]
    owner_id: str
    parent_turn_id: str
    source: str
    options: tuple[str, ...]
    future: Future
    permission_options: tuple[PermissionOption, ...] = ()
    _receipt: _DecisionReceipt = field(
        default_factory=_DecisionReceipt,
        repr=False,
        compare=False,
    )

    @property
    def option_keys(self) -> tuple[str, ...]:
        if self.permission_options:
            return tuple(option.key for option in self.permission_options)
        return tuple(f"choice_{index}" for index in range(len(self.options)))

    @property
    def decision_source(self) -> str | None:
        return self._receipt.source


class PermissionBroker:
    """Own one active confirmation while preserving every caller's Future."""

    def __init__(
        self,
        activate_prompt: Callable[[PermissionRequest], None] | None = None,
        dismiss_prompt: Callable[[], None] | None = None,
    ) -> None:
        self._activate_prompt = activate_prompt or (lambda request: None)
        self._dismiss_prompt = dismiss_prompt or (lambda: None)
        self._has_prompt_handlers = activate_prompt is not None
        self._active: PermissionRequest | None = None
        self._queued: deque[PermissionRequest] = deque()
        self._lock = threading.Lock()

    def has_prompt_handlers(self) -> bool:
        with self._lock:
            return self._has_prompt_handlers

    def set_prompt_handlers(
        self,
        activate_prompt: Callable[[PermissionRequest], None],
        dismiss_prompt: Callable[[], None],
    ) -> None:
        with self._lock:
            self._activate_prompt = activate_prompt
            self._dismiss_prompt = dismiss_prompt
            self._has_prompt_handlers = True
            active = self._active
        if active is not None and self.is_active(active.request_id):
            activate_prompt(active)

    def enqueue(
        self,
        function_name: str,
        arguments: Mapping[str, object],
        owner_id: str,
        parent_turn_id: str,
        source: str,
        options: (
            list[str]
            | tuple[str, ...]
            | list[PermissionOption]
            | tuple[PermissionOption, ...]
            | None
        ) = None,
    ) -> PermissionRequest:
        raw_choices = tuple(options or (
            "Yes, 同意本次操作 (y)",
            "No, 拒绝本次操作 (n)",
            "Always, 本任务同类操作放行 (a)",
        ))
        if raw_choices and all(isinstance(choice, PermissionOption) for choice in raw_choices):
            permission_options = tuple(raw_choices)
            if not 1 <= len(permission_options) <= 4:
                raise ValueError("keyed permission options must contain 1 to 4 items")
        elif raw_choices and all(isinstance(choice, str) for choice in raw_choices):
            if not 1 <= len(raw_choices) <= 3:
                raise ValueError("legacy permission options must contain 1 to 3 items")
            permission_options = tuple(
                PermissionOption(f"choice_{index}", choice)
                for index, choice in enumerate(raw_choices)
            )
        else:
            raise ValueError("permission request options must use one consistent type")
        choices = tuple(option.label for option in permission_options)
        request = PermissionRequest(
            request_id=f"permission-{uuid.uuid4().hex[:10]}",
            function_name=str(function_name),
            arguments=dict(arguments),
            owner_id=str(owner_id),
            parent_turn_id=str(parent_turn_id),
            source=str(source),
            options=choices,
            permission_options=permission_options,
            future=Future(),
        )
        activate = False
        with self._lock:
            if self._active is None:
                self._active = request
                activate = True
            else:
                self._queued.append(request)
        if activate:
            self._activate_prompt(request)
        return request

    def active_function_name(self, request_id: str) -> str | None:
        with self._lock:
            request = self._active
            if request is None or request.request_id != request_id:
                return None
            return request.function_name

    @staticmethod
    def _normalize_decision_source(decision_source: str | None) -> str | None:
        if decision_source is None:
            return None
        cleaned = str(decision_source).strip()
        return cleaned or None

    def _finalize_active_locked(
        self,
        request: PermissionRequest,
        choice_index: int,
        custom_answer: str | None,
        decision_source: str | None,
    ) -> tuple[int | str, PermissionRequest | None]:
        custom: str | None = None
        if custom_answer is not None and str(custom_answer).strip():
            # 自由文本回答仅对 ask_user 开放：其余权限请求的选项语义是
            # 允许/拒绝/任务放行等选项无法由自由文本可靠映射，按取消处理
            if request.function_name == "ask_user":
                custom = str(custom_answer).strip()
            else:
                choice_index = CANCELLED_RESULT
        else:
            # choice_index 可能是 UI 层透传的任意值：无法解析为整数时与越界索引
            # 一样按取消处理，绝不让 int() 的 ValueError 击穿持锁路径
            try:
                choice_index = int(choice_index)
            except (TypeError, ValueError):
                choice_index = CANCELLED_RESULT
            # 越界索引统一按取消处理，避免调用方 KeyError / 语义不一致
            if not 0 <= choice_index < len(request.options):
                choice_index = CANCELLED_RESULT

        receipt = request._receipt
        if custom is None and choice_index == CANCELLED_RESULT:
            receipt.cancelled = True
            receipt.source = None
            receipt.option_key = None
        else:
            receipt.cancelled = False
            receipt.source = self._normalize_decision_source(decision_source)
            receipt.option_key = (
                request.option_keys[choice_index]
                if custom is None and 0 <= choice_index < len(request.option_keys)
                else None
            )
        receipt.resolved = True
        self._active = self._queued.popleft() if self._queued else None
        return (custom if custom is not None else choice_index), self._active

    def resolve(
        self,
        request_id: str,
        choice_index: int,
        custom_answer: str | None = None,
        *,
        decision_source: str | None = None,
    ) -> bool:
        with self._lock:
            request = self._active
            if (
                request is None
                or request.request_id != request_id
                or request._receipt.resolved
                or request.future.done()
            ):
                return False
            result, next_request = self._finalize_active_locked(
                request, choice_index, custom_answer, decision_source
            )

        if not request.future.done():
            request.future.set_result(result)
        self._show_next(next_request)
        return True

    def resolve_by_key(
        self,
        request_id: str,
        option_key: str,
        *,
        decision_source: str | None = None,
    ) -> bool:
        with self._lock:
            request = self._active
            if (
                request is None
                or request.request_id != request_id
                or request._receipt.resolved
                or request.future.done()
            ):
                return False
            try:
                choice_index = request.option_keys.index(str(option_key))
            except ValueError:
                return False
            result, next_request = self._finalize_active_locked(
                request, choice_index, None, decision_source
            )

        if not request.future.done():
            request.future.set_result(result)
        self._show_next(next_request)
        return True

    def cancel_turn(self, parent_turn_id: str) -> int:
        return self._cancel(lambda request: request.parent_turn_id == parent_turn_id)

    def cancel_owner(self, owner_id: str) -> int:
        return self._cancel(lambda request: request.owner_id == owner_id)

    def cancel_all(self) -> int:
        """Cancel every active/queued request during application shutdown."""
        return self._cancel(lambda _request: True)

    def active_request(self) -> PermissionRequest | None:
        with self._lock:
            return self._active

    def is_active(self, request_id: str) -> bool:
        with self._lock:
            return self._active is not None and self._active.request_id == request_id

    def has_owner(self, owner_id: str) -> bool:
        normalized = str(owner_id)
        with self._lock:
            if self._active is not None and self._active.owner_id == normalized:
                return True
            return any(request.owner_id == normalized for request in self._queued)

    def _cancel(self, predicate: Callable[[PermissionRequest], bool]) -> int:
        cancelled: list[PermissionRequest] = []
        active_changed = False
        with self._lock:
            if self._active is not None and predicate(self._active):
                cancelled.append(self._active)
                self._active = None
                active_changed = True

            remaining: deque[PermissionRequest] = deque()
            while self._queued:
                request = self._queued.popleft()
                if predicate(request):
                    cancelled.append(request)
                else:
                    remaining.append(request)
            self._queued = remaining

            if self._active is None and self._queued:
                self._active = self._queued.popleft()
            next_request = self._active
            for request in cancelled:
                if not request._receipt.resolved:
                    request._receipt.cancelled = True
                    request._receipt.source = None
                    request._receipt.option_key = None
                    request._receipt.resolved = True

        for request in cancelled:
            if not request.future.done():
                request.future.set_result(CANCELLED_RESULT)
        if active_changed:
            self._show_next(next_request)
        return len(cancelled)

    def _show_next(self, request: PermissionRequest | None) -> None:
        # 注意：此方法可能由后台 worker 线程通过 resolve()/cancel_turn() 间接调用。
        # _activate_prompt 和 _dismiss_prompt 回调在注册时必须已内部使用
        # schedule_ui / app_instance.loop.call_soon_threadsafe 跳回 UI 主线程，
        # 绝不能在回调内直接操作 prompt_toolkit 的 UI 状态。
        if request is None:
            self._dismiss_prompt()
        else:
            self._activate_prompt(request)


permission_broker = PermissionBroker()
