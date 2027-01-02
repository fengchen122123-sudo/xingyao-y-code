from __future__ import annotations

import logging
import threading
import time

try:
    from core.memory_compressor import DEFAULT_IDLE_MAINTENANCE_SECONDS
except Exception:  # pragma: no cover - memory_compressor 导入失败时保持兜底默认
    DEFAULT_IDLE_MAINTENANCE_SECONDS = 240

_LOGGER = logging.getLogger(__name__)

BLOB_GC_MIN_INTERVAL_SECONDS = 3600

ARCHIVE_SWEEP_MIN_INTERVAL_SECONDS = 3600

#: 连续回合触发阈值：默认连续 8 个回合都没等到完整空闲窗口时，把学习与维护
#: 的等待窗口提前到停手 5 秒（而不是等满 240 秒），避免连续干活一整天学不到东西。
DEFAULT_LEARN_TURN_THRESHOLD = 8

#: 达到连续回合阈值后使用的短等待窗口（秒）；用户停手读回复的间隙即可跑完。
FORCED_LEARN_DELAY_SECONDS = 5


def _thread_session_scope(session):
    """按给定会话绑定线程级会话上下文；空会话名或上下文不可用时为 no-op。"""
    from contextlib import nullcontext

    clean = str(session or "").strip()
    if not clean:
        return nullcontext()
    try:
        from core import app_context

        scope_fn = getattr(app_context, "thread_session_scope", None)
        if callable(scope_fn):
            return scope_fn(clean)
    except Exception:
        pass
    return nullcontext()


def _run_self_learning(session, manager, model_cfg):
    """线程体：跑一次回合学习，并在闲时按日节流尝试梦境整理与自我演化。

    任何异常只记 debug，绝不外溢到线程外。
    必须绑定线程级会话：学习线程在后台异步触发，若不绑定，memory_filter
    决策写审计时 `_current_session_id()` 会退回到 UI 当前正在查看的会话，
    把旧会话抽取出的记忆决策张冠李戴记到当前会话里。
    """
    try:
        from core.learning import maybe_run_daily_dream_evolution, run_turn_learning

        with _thread_session_scope(session):
            run_turn_learning(session, manager, model_cfg)
            maybe_run_daily_dream_evolution(model_cfg)
    except Exception:
        _LOGGER.debug("会话 %s 回合学习失败（已忽略）", session, exc_info=True)
    # 她的小日子：搭现有学习线程的空闲窗口轻量推进小目标（默认关闭时零开销）
    try:
        from core.companion_goals import maybe_tick

        maybe_tick(model_cfg)
    except Exception:
        _LOGGER.debug("会话 %s 小目标闲时推进失败（已忽略）", session, exc_info=True)


def get_idle_maintenance_seconds():
    """闲时维护触发延时（秒，0 关闭）；读 config 失败回落默认值。"""
    try:
        from core.memory_compressor import _load_compression_config
        return max(0, int(
            _load_compression_config().get(
                "idle_maintenance_seconds", DEFAULT_IDLE_MAINTENANCE_SECONDS
            )
        ))
    except Exception:
        return DEFAULT_IDLE_MAINTENANCE_SECONDS


def get_learn_turn_threshold():
    """连续回合阈值（0 关闭该加速）；读 config 失败回落默认值。"""
    try:
        from core.memory_compressor import _load_compression_config
        return max(0, int(
            _load_compression_config().get(
                "learn_turn_threshold", DEFAULT_LEARN_TURN_THRESHOLD
            )
        ))
    except Exception:
        return DEFAULT_LEARN_TURN_THRESHOLD


class IdleMaintenanceService:

    def __init__(self):
        self._condition = threading.Condition()
        self._entries = {}
        self._busy = set()
        self._cancel_events = {}
        self._thread = None
        self._shutdown = False
        self._last_blob_gc_at = None
        self._last_archive_sweep_at = None
        #: 每会话连续回合计数，用于把学习窗口从完整空闲提前到短等待
        self._learn_turn_counts: dict[str, int] = {}

    def on_turn_started(self, session):
        """回合开始：撤销该会话未触发的空闲任务，协作中断在跑的闲时压缩。

        中断只作用于闲时压缩自身（cancel_event → 压缩侧 _cancellable_sleep
        与 429 退避检查点）；若压缩请求已在飞行中，交由压缩完成后的 CAS 水位
        与回合组装协议兜底，不做硬杀。
        """
        with self._condition:
            self._busy.add(str(session or ""))
            self._entries.pop(str(session or ""), None)
            event = self._cancel_events.get(str(session or ""))
            self._condition.notify_all()
        if event is not None:
            event.set()

    def on_turn_finished(self, session, notify=None):
        """回合结束：按配置延时调度闲时维护（0 = 关闭，不调度）。

        连续干活时“完全空闲满 240 秒”可能永远等不到，因此另设连续回合阈值：
        攒够 N 个回合后把等待窗口压缩到 FORCED_LEARN_DELAY_SECONDS，
        用户停手读回复的间隙就足以跑完一次学习与维护。
        """
        session = str(session or "")
        delay = get_idle_maintenance_seconds()
        with self._condition:
            self._busy.discard(session)
            if delay <= 0 or self._shutdown:
                self._condition.notify_all()
                return
            threshold = get_learn_turn_threshold()
            if threshold > 0:
                count = self._learn_turn_counts.get(session, 0) + 1
                if count >= threshold:
                    # 达到阈值：计数归零，等待窗口压缩到短窗口
                    self._learn_turn_counts[session] = 0
                    delay = min(delay, FORCED_LEARN_DELAY_SECONDS)
                else:
                    self._learn_turn_counts[session] = count
            self._entries[session] = {
                "deadline": time.monotonic() + delay,
                "notify": notify,
            }
            self._ensure_thread_locked()
            self._condition.notify_all()

    def status(self):
        with self._condition:
            return {
                "pending": len(self._entries),
                "busy": len(self._busy),
                "compressing": len(self._cancel_events),
            }

    def shutdown(self):
        with self._condition:
            self._shutdown = True
            self._entries.clear()
            self._learn_turn_counts.clear()
            self._condition.notify_all()

    def _ensure_thread_locked(self):
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(
                target=self._run, name="idle-maintenance-scheduler", daemon=True,
            )
            self._thread.start()

    def _run(self):
        while True:
            with self._condition:
                while True:
                    if self._shutdown:
                        return
                    if not self._entries:
                        self._condition.wait()
                        continue
                    session = min(
                        self._entries, key=lambda s: self._entries[s]["deadline"]
                    )
                    remaining = self._entries[session]["deadline"] - time.monotonic()
                    if remaining > 0:
                        self._condition.wait(timeout=remaining)
                        continue
                    entry = dict(self._entries.pop(session))
                    entry["session"] = session
                    break
            if session in self._busy:
                continue
            threading.Thread(
                target=self._run_maintenance,
                args=(entry,),
                name=f"idle-maintenance-{session}",
                daemon=True,
            ).start()

    def _run_maintenance(self, entry):
        session = entry["session"]
        notify = entry.get("notify")
        cancel_event = threading.Event()
        self_registered = False
        with self._condition:
            if self._shutdown or session in self._busy:
                return
            if session in self._cancel_events:
                # 已有闲时压缩在跑：复用其注册事件，绝不覆盖——覆盖会让在跑
                # 压缩的事件失去注册，回合开始（on_turn_started）再也中断不到它
                cancel_event = self._cancel_events[session]
            else:
                self._cancel_events[session] = cancel_event
                self_registered = True
        try:
            with _thread_session_scope(session):
                self._do_maintenance(session, notify, cancel_event)
        except Exception:
            _LOGGER.debug("会话 %s 闲时维护异常（已忽略）", session, exc_info=True)
        finally:
            with self._condition:
                if self_registered and self._cancel_events.get(session) is cancel_event:
                    self._cancel_events.pop(session, None)

    def _do_maintenance(self, session, notify, cancel_event):
        from core.app_context import get_manager

        manager = get_manager()
        if manager is None:
            return
        # 先解析当前激活模型与水位线基线：低于 0.60 / 0.80 水位时绝不改写历史工具
        # 结果，避免空闲 240s 后把 Kimi/GLM/Qwen/LongCat/Claude 等无账本模型的
        # 前缀 KV 缓存全部打废。
        try:
            from core.model_manager import get_active_model
            active = get_active_model(session)
        except Exception:
            active = None
        window = int(active.get("context_window") or 0) if active else 0
        baseline = None
        watermark_window = 0
        precompress_ratio = 0.0
        summarize_ratio = 0.95
        if active and window > 0:
            try:
                from core.agent_service import (
                    ELIDE_RATIO,
                    SNIP_RATIO,
                    SUMMARIZE_RATIO,
                    get_session_token_baseline,
                )
                from core.memory_compressor import (
                    get_precompress_ratio,
                    get_watermark_base_tokens,
                )

                summarize_ratio = SUMMARIZE_RATIO
                history = manager.get_history_for_llm(session)
                model_name = active.get("litellm_model") or ""
                api_base = active.get("base_url") or ""
                baseline = get_session_token_baseline(
                    manager, session, model_name,
                    history=history, api_base=api_base,
                )
                watermark_base = get_watermark_base_tokens(model_name)
                watermark_window = min(window, watermark_base) if watermark_base else window
                precompress_ratio = get_precompress_ratio()

                if baseline > watermark_window * SNIP_RATIO:
                    try:
                        snipped, _ = manager.maintain_tool_results(session, tier=1)
                        if snipped:
                            history = manager.get_history_for_llm(session)
                            baseline = get_session_token_baseline(
                                manager, session, model_name,
                                history=history, api_base=api_base,
                            )
                    except Exception:
                        _LOGGER.debug("会话 %s 闲时 tier=1 维护失败", session, exc_info=True)
                if baseline > watermark_window * ELIDE_RATIO:
                    try:
                        _, elided = manager.maintain_tool_results(session, tier=2)
                        if elided:
                            history = manager.get_history_for_llm(session)
                            baseline = get_session_token_baseline(
                                manager, session, model_name,
                                history=history, api_base=api_base,
                            )
                    except Exception:
                        _LOGGER.debug("会话 %s 闲时 tier=2 维护失败", session, exc_info=True)
            except Exception:
                _LOGGER.debug("会话 %s 闲时水位维护评估失败", session, exc_info=True)

        try:
            from core.media_store import prune_orphan_blobs, prune_orphan_tmp

            prune_orphan_tmp()
            now = time.monotonic()
            if (
                self._last_blob_gc_at is None
                or now - self._last_blob_gc_at >= BLOB_GC_MIN_INTERVAL_SECONDS
            ):
                self._last_blob_gc_at = now
                prune_orphan_blobs(manager.iter_referenced_media_digests())
        except Exception:
            _LOGGER.debug("会话 %s 闲时媒体仓库治理失败", session, exc_info=True)

        try:
            now = time.monotonic()
            if (
                self._last_archive_sweep_at is None
                or now - self._last_archive_sweep_at >= ARCHIVE_SWEEP_MIN_INTERVAL_SECONDS
            ):
                self._last_archive_sweep_at = now
                stats = manager.sweep_tool_result_archive()
                if stats.get("expired") or stats.get("evicted"):
                    _LOGGER.debug(
                        "会话 %s 归档治理：过期 %s 条，淘汰 %s 条",
                        session, stats["expired"], stats["evicted"],
                    )
        except Exception:
            _LOGGER.debug("会话 %s 归档治理失败", session, exc_info=True)

        # 回合学习（自我演化接线）：闲时窗口恰好没有回合在跑，是跑一次学习的
        # 最佳时机。学习要调大模型（60 秒超时），因此只起独立守护线程、绝不在
        # 维护线程里同步等待——否则会拖住闲时压缩的推进与后续会话的维护排期。
        # 取不到激活模型（含无 api_key）时直接跳过，不写日志噪声；线程内部
        # 再包一层 try/except 只记 debug，异常一律不外溢。
        if active:
            learning_model = (
                active.get("litellm_model") or active.get("model") or ""
            )
            learning_key = active.get("api_key") or ""
            if learning_model and str(learning_key).strip():
                model_cfg = (
                    learning_model,
                    learning_key,
                    active.get("base_url") or "",
                )
                try:
                    threading.Thread(
                        target=_run_self_learning,
                        args=(session, manager, model_cfg),
                        name=f"self-learning-{session}",
                        daemon=True,
                    ).start()
                except Exception:
                    _LOGGER.debug("会话 %s 学习线程启动失败", session, exc_info=True)

        if cancel_event.is_set():
            return

        # LLM 压缩：水位达标才触发，复用预压缩入口的防抖/防重入/notify 管道
        if not active or window <= 0 or baseline is None:
            return
        try:
            from core.agent_service import _trigger_background_precompress

            threshold = precompress_ratio if precompress_ratio > 0 else summarize_ratio
            if baseline <= watermark_window * threshold:
                return
            done = threading.Event()
            spawned = _trigger_background_precompress(
                manager, session, active.get("litellm_model") or "",
                active.get("api_key") or "", active.get("base_url") or "",
                cancel_event, notify, done_event=done,
            )
            if spawned:
                done.wait()
        except Exception:
            _LOGGER.debug("会话 %s 闲时压缩触发失败", session, exc_info=True)


idle_maintenance_service = IdleMaintenanceService()
