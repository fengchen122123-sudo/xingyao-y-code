
import { nextTick, onMounted, onUnmounted, ref, watch, type Ref } from 'vue';

export interface BrowserRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface UseEmbeddedBrowserSurfaceOptions {
  isActive: () => boolean;
  shouldShowSurface: () => boolean;
  getSurfaceEl: () => HTMLElement | null;
  /**
   * 包含区元素 getter（可选）：所有上报矩形都会被夹紧（交集）到该元素
   * 矩形内。原生控件绘制在 DOM 之上、不受 overflow:hidden 裁剪，测量源
   * 一旦给出越出包含区的矩形，控件就会盖住界面其它区域——这个夹紧是
   * 「原生表面绝不逃出面板」的最后防线。
   */
  getClampEl?: () => HTMLElement | null;
  getZoom?: () => number;
  getSessionName?: () => string;
  /** 当前活动浏览器标签 id（多标签）：随 open 上报，后端据此切换活动标签控件。 */
  getTabId?: () => string;
  /** 后端内核就绪状态（如 store.embeddedBrowser.ready）：用于把 opening 推进到 ready */
  isHostReady?: () => boolean;
  /** 后端当前表面阶段（'idle' | 'opening' | 'ready' | 'hidden' | 'error'） */
  getHostPhase?: () => string;
  /** 后端当前最新表面代次（calibrate / 事件同步用） */
  getHostSurfaceGeneration?: () => number;
  /** 外部重同步信号（如切会话完成后端更新后自增） */
  getResyncKey?: () => number;
  /** 平台不支持时返回 true：完全不发桥调用，避免无谓报错 */
  isUnsupported: () => boolean;
  onUnsupported?: () => void;
}

export type EmbeddedSurfacePhase = 'idle' | 'opening' | 'ready' | 'hidden' | 'error';

export interface UseEmbeddedBrowserSurfaceApi {
  surfaceVisible: Ref<boolean>;
  occluded: Ref<boolean>;
  surfacePhase: Ref<EmbeddedSurfacePhase>;
  surfaceGeneration: Ref<number>;
  syncNow: () => Promise<any> | null;
  /** 重测并强制把当前矩形重报一次给宿主：兜底窗口最大化/还原后原生控件
   *  滞留在旧 bounds 的情形（同矩形重复 set_bounds 幂等）。 */
  forceResync: () => void;
  navigate: (url: string) => void;
  request: (method: string, ...args: unknown[]) => void;
  /** 宿主进程回推的就绪状态：Open 回调可能停在 opening，不能据此一直盖住页面。 */
  noteHostState: (state: { ready?: boolean; visible?: boolean; phase?: string }) => void;
}

const MIN_SIDE = 2;
const POLL_MS = 400;
const BOUNDS_HEARTBEAT_MS = 2000;

function readApi(): any {
  try {
    return (window as any).pywebview?.api ?? null;
  } catch {
    return null;
  }
}

function currentZoom(opts: UseEmbeddedBrowserSurfaceOptions): number {
  try {
    const z = opts.getZoom?.();
    return typeof z === 'number' && Number.isFinite(z) && z > 0 ? z : 1;
  } catch {
    return 1;
  }
}

/** 派发一次桥调用；返回 Promise（失败/缺方法都归一为 null，绝不抛出） */
function callApi(method: string, ...args: unknown[]): Promise<any> {
  try {
    const api = readApi();
    const fn = api?.[method];
    if (typeof fn !== 'function') return Promise.resolve(null);
    const result = fn.apply(api, args);
    return result && typeof result.then === 'function'
      ? result.catch(() => null)
      : Promise.resolve(result);
  } catch {
    return Promise.resolve(null);
  }
}

export function useEmbeddedBrowserSurface(
  opts: UseEmbeddedBrowserSurfaceOptions,
): UseEmbeddedBrowserSurfaceApi {
  const surfaceVisible = ref(false);
  const occluded = ref(false);
  const surfacePhase = ref<EmbeddedSurfacePhase>('idle');
  const surfaceGeneration = ref(0);

  let disposed = false;
  let lastVisible = false;
  let lastShownSession = '';
  let lastRectKey = '';
  let pendingNavUrl = '';
  let desiredGeneration = 0;
  let openAckedGeneration = 0;
  let hostChain: Promise<unknown> = Promise.resolve();

  function syncBackendGeneration(raw: unknown): void {
    const num = Number(raw);
    if (Number.isFinite(num) && num > desiredGeneration) {
      desiredGeneration = num;
    }
  }

  function enqueueHost<T>(fn: () => Promise<T>): Promise<T> {
    const next = hostChain.then(fn, fn);
    hostChain = next.then(() => undefined, () => undefined);
    return next;
  }

  function currentSession(): string {
    try {
      return String(opts.getSessionName?.() || '');
    } catch {
      return '';
    }
  }

  function currentTabId(): string {
    try {
      return String(opts.getTabId?.() || '');
    } catch {
      return '';
    }
  }

  function markUnsupported(): void {
    try { opts.onUnsupported?.(); } catch { }
  }

  function dispatch(method: string, ...args: unknown[]): void {
    void callApi(method, ...args).then((res) => {
      if (res && res.ok === false && res.error === 'unsupported_platform') markUnsupported();
    });
  }

  function measure(el: HTMLElement): BrowserRect {
    const r = el.getBoundingClientRect();
    return clampRect(el, {
      x: Math.round(r.left),
      y: Math.round(r.top),
      width: Math.round(r.width),
      height: Math.round(r.height),
    });
  }

  /** 把矩形夹紧（交集）到包含区内：测量源越出包含区的部分直接裁掉。
   *  量包含区自身时不夹紧（恒等交集）；包含区不可用（缺元素/零尺寸/
   *  异常）时不夹紧，维持原行为。 */
  function clampRect(measured: HTMLElement, rect: BrowserRect): BrowserRect {
    const clampEl = opts.getClampEl?.();
    if (!clampEl || clampEl === measured) return rect;
    try {
      const b = clampEl.getBoundingClientRect();
      if (b.width <= 0 || b.height <= 0) return rect;
      const left = Math.max(rect.x, Math.round(b.left));
      const top = Math.max(rect.y, Math.round(b.top));
      const right = Math.min(rect.x + rect.width, Math.round(b.right));
      const bottom = Math.min(rect.y + rect.height, Math.round(b.bottom));
      return {
        x: left,
        y: top,
        width: Math.max(0, right - left),
        height: Math.max(0, bottom - top),
      };
    } catch {
      return rect;
    }
  }

  function rectKey(rect: BrowserRect): string {
    return `${rect.x},${rect.y},${rect.width},${rect.height}`;
  }

  // 5 点 elementFromPoint 遮挡启发式检测（中心 + 四角内缩采样）：
  // 命中 null（不在视口内）或外部元素即判定被遮挡。
  // 注：CSS pointer-events:none 或恰好落在采样点之间的微小浮层可能漏检，
  // 因此已知弹窗、抽屉、画笔与窄面板退化预览均须叠加显式 shouldShowSurface 门控；
  // 未知系统/自定义覆盖层按 best-effort 兜底处理。
  function detectOccluded(el: HTMLElement, rect: BrowserRect): boolean {
    try {
      if (typeof document === 'undefined' || typeof document.elementFromPoint !== 'function') return false;
      const dx = Math.min(8, Math.max(1, rect.width * 0.1));
      const dy = Math.min(8, Math.max(1, rect.height * 0.1));
      const points: Array<[number, number]> = [
        [rect.x + rect.width / 2, rect.y + rect.height / 2],
        [rect.x + dx, rect.y + dy],
        [rect.x + Math.max(dx, rect.width - dx), rect.y + dy],
        [rect.x + dx, rect.y + Math.max(dy, rect.height - dy)],
        [rect.x + Math.max(dx, rect.width - dx), rect.y + Math.max(dy, rect.height - dy)],
      ];
      for (const [px, py] of points) {
        const hit = document.elementFromPoint(px, py);
        if (!(hit && (hit === el || el.contains(hit)))) return true;
      }
      return false;
    } catch {
      return false;
    }
  }

  function canShow(rect: BrowserRect): boolean {
    if (!opts.isActive() || !opts.shouldShowSurface() || opts.isUnsupported()) return false;
    return rect.width >= MIN_SIDE && rect.height >= MIN_SIDE;
  }

  function hide(sessionOverride?: string): void {
    const wasActive = lastVisible || surfacePhase.value === 'opening' || surfacePhase.value === 'ready';
    if (!wasActive) return;
    lastVisible = false;
    surfaceVisible.value = false;
    lastRectKey = '';
    desiredGeneration += 1;
    const gen = desiredGeneration;
    surfaceGeneration.value = gen;
    surfacePhase.value = 'hidden';
    // 切换会话时前端 currentSessionName 已先切成目标会话，但后端 switch_session
    // 仍在途：必须携带当初打开表面的原会话名（lastShownSession）发 hide，否则
    // 后端会因「目标会话还不是前台」把 hide 拒成 not_visible，旧原生控件残留在屏幕。
    const session = sessionOverride !== undefined
      ? sessionOverride
      : (lastShownSession || currentSession());
    lastShownSession = '';
    const hidePromise = callApi('browser_pane_hide', session, gen).then((res) => {
      if (res && res.ok === false && res.error === 'unsupported_platform') markUnsupported();
      else if (res?.stale) syncBackendGeneration(res?.surface_generation ?? res?.state?.surface_generation);
    });
    // hide 必须立刻到达宿主（不得被阻塞的 open 卡死），同时让后续 show/set_bounds 串行等待 hide 落地
    hostChain = Promise.all([hostChain, hidePromise]).then(() => undefined, () => undefined);
  }

  function show(rect: BrowserRect, url = '', retryCount = 0): Promise<any> {
    lastVisible = true;
    surfaceVisible.value = true;
    lastRectKey = rectKey(rect);
    desiredGeneration += 1;
    const gen = desiredGeneration;
    surfaceGeneration.value = gen;
    surfacePhase.value = 'opening';
    const zoom = currentZoom(opts);
    const session = currentSession();
    lastShownSession = session;
    let retryArgs: { url: string; nextRetry: number; syncedGen: number } | null = null;
    const hostResult = enqueueHost(() => {
      if (disposed || !lastVisible || gen !== desiredGeneration) {
        return Promise.resolve({ ok: false, stale: true });
      }
      return callApi('browser_pane_open', rect, url, zoom, session, gen, currentTabId()).then((res) => {
        if (disposed || !lastVisible || gen !== desiredGeneration) {
          return res;
        }
        if (res && res.deferred) {
          lastVisible = false;
          surfaceVisible.value = false;
          lastRectKey = '';
          surfacePhase.value = 'idle';
          return res;
        }
        if (res?.stale) {
          syncBackendGeneration(res?.surface_generation ?? res?.state?.surface_generation);
          if (retryCount < 2) {
            retryArgs = { url, nextRetry: retryCount + 1, syncedGen: desiredGeneration };
            return res;
          }
          surfacePhase.value = 'error';
          return res;
        }
        if (res && res.ok === false) {
          if (res.error === 'unsupported_platform') {
            markUnsupported();
          } else {
            surfacePhase.value = 'error';
          }
          return res;
        }
        openAckedGeneration = gen;
        syncBackendGeneration(res?.surface_generation ?? res?.state?.surface_generation);
        const hostPhase = opts.getHostPhase?.() ?? '';
        const hostReady = Boolean(opts.isHostReady?.());
        if (res?.phase === 'error' || hostPhase === 'error') {
          surfacePhase.value = 'error';
        } else if (res?.phase === 'opening' && !hostReady && hostPhase !== 'ready') {
          surfacePhase.value = 'opening';
        } else {
          surfacePhase.value = 'ready';
        }
        return res;
      });
    });
    return hostResult.then((res) => {
      if (!retryArgs) return res;
      const { syncedGen, nextRetry } = retryArgs;
      if (disposed || !lastVisible || desiredGeneration !== syncedGen) return res;
      const latestEl = opts.getSurfaceEl();
      if (!latestEl) { hide(); return res; }
      const latestRect = measure(latestEl);
      occluded.value = detectOccluded(latestEl, latestRect);
      if (!canShow(latestRect) || occluded.value) { hide(); return res; }
      return show(latestRect, retryArgs.url, nextRetry);
    });
  }

  function noteHostState(state: { ready?: boolean; visible?: boolean; phase?: string }): void {
    if (disposed || !lastVisible || surfacePhase.value !== 'opening') return;
    if (state?.phase === 'error') {
      surfacePhase.value = 'error';
      return;
    }
    if (state?.phase === 'ready' || (state?.ready && state?.visible)) {
      surfacePhase.value = 'ready';
    }
  }

  function move(rect: BrowserRect, retryCount = 0): void {
    const gen = desiredGeneration;
    const zoom = currentZoom(opts);
    const session = currentSession();
    let recoverAction: { kind: 'open' | 'move'; nextRetry: number; syncedGen: number } | null = null;
    void enqueueHost(() => {
      if (disposed || !lastVisible || gen !== desiredGeneration) {
        return Promise.resolve();
      }
      return callApi('browser_pane_set_bounds', rect, zoom, session, gen).then((res) => {
        if (disposed || !lastVisible || gen !== desiredGeneration) {
          return;
        }
        if (res?.stale) {
          syncBackendGeneration(res?.surface_generation ?? res?.state?.surface_generation);
          if (retryCount < 2) {
            const needOpen =
              res?.state?.visible === false
              || res?.state?.phase === 'hidden'
              || res?.state?.phase === 'idle';
            recoverAction = {
              kind: needOpen ? 'open' : 'move',
              nextRetry: retryCount + 1,
              syncedGen: desiredGeneration,
            };
          }
          return;
        }
        if (res && res.ok === false) {
          if (res.error === 'unsupported_platform') {
            markUnsupported();
          } else if (res.error === 'not_open') {
            if (retryCount < 1) {
              recoverAction = {
                kind: 'open',
                nextRetry: retryCount + 1,
                syncedGen: desiredGeneration,
              };
            }
          } else {
            surfacePhase.value = 'error';
          }
        } else if (res && res.ok !== false && surfacePhase.value === 'opening') {
          if (res?.phase === 'ready' || opts.isHostReady?.() || opts.getHostPhase?.() === 'ready') {
            surfacePhase.value = 'ready';
          }
        }
      });
    }).then(() => {
      if (!recoverAction) return;
      const { kind, nextRetry, syncedGen } = recoverAction;
      if (disposed || !lastVisible || desiredGeneration !== syncedGen) return;
      const latestEl = opts.getSurfaceEl();
      if (!latestEl) { hide(); return; }
      const latestRect = measure(latestEl);
      occluded.value = detectOccluded(latestEl, latestRect);
      if (!canShow(latestRect) || occluded.value) { hide(); return; }
      if (kind === 'open') {
        void show(latestRect, '', nextRetry);
      } else {
        move(latestRect, nextRetry);
      }
    });
  }

  function sendNavigateToHost(url: string): Promise<any> {
    const session = currentSession();
    return session
      ? callApi('browser_pane_navigate', url, session)
      : callApi('browser_pane_navigate', url);
  }

  /** 同步一次；本次触发了「隐藏→显示」翻转时返回 open 的 Promise，否则 null */
  function syncNow(initialUrl = ''): Promise<any> | null {
    try {
      if (opts.isUnsupported()) { hide(); return null; }
      const el = opts.getSurfaceEl();
      if (!el) { hide(); return null; }
      const rect = measure(el);
      // occluded 只由检测结果赋值，hide 不再复位它（评审 S2：否则「因遮挡而
      // 隐藏」期间对外信号恒为 false，语义失真）
      occluded.value = detectOccluded(el, rect);
      if (!canShow(rect) || occluded.value) { hide(); return null; }
      if (!lastVisible) {
        const queuedUrl = pendingNavUrl;
        pendingNavUrl = '';
        const openUrl = initialUrl || queuedUrl;
        const p = show(rect, openUrl);
        if (queuedUrl && !initialUrl) {
          void p.then(() => enqueueHost(() => sendNavigateToHost(queuedUrl)));
        }
        return p;
      }
      const key = rectKey(rect);
      if (key !== lastRectKey) {
        lastRectKey = key;
        move(rect);
      }
      return null;
    } catch {
      /* 布局不可用时忽略本次同步 */
      return null;
    }
  }

  /** 重测并强制把当前矩形重报一次给宿主（同矩形重复 set_bounds 幂等）。
   *  syncNow 负责状态机（隐藏/显示/移动去重），随后无条件 move 一次，
   *  兜底原生控件因窗口最大化/还原重建而滞留在旧 bounds 的情形。 */
  function forceResync(): void {
    if (disposed) return;
    try {
      syncNow();
      if (!lastVisible) return;
      const el = opts.getSurfaceEl();
      if (!el) return;
      const rect = measure(el);
      occluded.value = detectOccluded(el, rect);
      if (!canShow(rect) || occluded.value) return;
      move(rect);
    } catch {
      /* 布局不可用时跳过本次重报 */
    }
  }

  function navigate(url: string): void {
    if (!url || opts.isUnsupported()) return;
    const sendNavigate = () => sendNavigateToHost(url);
    // 评审 B1：pywebview 对每个 api 调用独立派发，open 与 navigate 背靠背
    // 发出时到达顺序无保证，且 WebView2 内核初始化是异步的——首次导航极易
    // 撞上 not_open/not_ready 被静默丢弃；更关键的是右栏刚从隐藏态展开的
    // 同一帧内占位区尚为 0×0，此时 syncNow() 返回 null，若直接发无 tab_id
    // 的 browser_pane_navigate，后端会在默认 tab-1 建孤儿控件，下一帧前端
    // 再用真实 tab_id open 空白页导致永远停在 about:blank。
    // 因此 !lastVisible 时：能立即测量就带 url open + 串行 navigate；尚不可
    // 测量则暂存 pendingNavUrl，等下一帧布局就绪触发 syncNow() 时随 open 落地。
    if (!lastVisible) {
      const opening = syncNow(url);
      if (opening && typeof opening.then === 'function') {
        pendingNavUrl = '';
        void opening.then(() => enqueueHost(sendNavigate));
        return;
      }
      pendingNavUrl = url;
      return;
    }
    pendingNavUrl = '';
    void enqueueHost(sendNavigate);
  }

  function request(method: string, ...args: unknown[]): void {
    if (opts.isUnsupported()) return;
    dispatch(method, ...args);
  }

  let ro: ResizeObserver | null = null;
  const onViewportChange = () => syncNow();
  let pollTimer: ReturnType<typeof setInterval> | undefined;
  let beatTimer: ReturnType<typeof setInterval> | undefined;

  onMounted(() => {
    const el = opts.getSurfaceEl();
    if (el && typeof ResizeObserver !== 'undefined') {
      try {
        ro = new ResizeObserver(() => syncNow());
        ro.observe(el);
      } catch { ro = null; }
    }
    window.addEventListener('resize', onViewportChange);
    window.addEventListener('scroll', onViewportChange, true);
    pollTimer = setInterval(() => { if (opts.isActive()) syncNow(); }, POLL_MS);
    beatTimer = setInterval(() => {
      // 心跳：可见时按当前表面代次重报矩形，兜底丢失的尺寸/位置事件
      if (!opts.isActive() || !lastVisible) return;
      const target = opts.getSurfaceEl();
      if (target) move(measure(target));
    }, BOUNDS_HEARTBEAT_MS);
    void nextTick(() => syncNow());
  });

  onUnmounted(() => {
    if (ro) { try { ro.disconnect(); } catch { } ro = null; }
    window.removeEventListener('resize', onViewportChange);
    window.removeEventListener('scroll', onViewportChange, true);
    if (pollTimer !== undefined) { clearInterval(pollTimer); pollTimer = undefined; }
    if (beatTimer !== undefined) { clearInterval(beatTimer); beatTimer = undefined; }
    // 组件销毁（面板整块卸载）时先让宿主 hide 原生表面再置 disposed，避免残留与误丢弃 hide
    hide();
    disposed = true;
  });

  watch(() => opts.isActive(), () => syncNow(), { flush: 'post' });
  watch(() => opts.shouldShowSurface(), () => syncNow(), { flush: 'post' });

  if (opts.isHostReady || opts.getHostPhase) {
    watch(
      () => [opts.isHostReady?.() ?? false, opts.getHostPhase?.() ?? ''] as const,
      ([ready, phase]) => {
        if (disposed || !lastVisible) return;
        if (surfacePhase.value !== 'opening') return;
        if (openAckedGeneration !== desiredGeneration) return;
        if (phase === 'error') {
          surfacePhase.value = 'error';
        } else if (ready || phase === 'ready') {
          surfacePhase.value = 'ready';
        }
      },
    );
  }

  if (opts.getHostSurfaceGeneration) {
    watch(
      () => opts.getHostSurfaceGeneration?.() ?? 0,
      (hostGen) => {
        if (disposed) return;
        if (!lastVisible) {
          syncBackendGeneration(hostGen);
          return;
        }
        const hostPhase = opts.getHostPhase?.() ?? '';
        if (
          openAckedGeneration === desiredGeneration
          && hostGen > desiredGeneration
          && (hostPhase === 'hidden' || hostPhase === 'idle')
        ) {
          syncBackendGeneration(hostGen);
          lastVisible = false;
          surfaceVisible.value = false;
          lastRectKey = '';
          void nextTick(() => syncNow());
        }
      },
    );
  }

  if (opts.getSessionName) {
    watch(
      () => opts.getSessionName?.() ?? '',
      (_next, prev) => {
        if (disposed) return;
        // 切换会话立即收起原会话表面（带原会话名 prev），不能只清本地标志而不通知宿主
        if (lastVisible || surfacePhase.value === 'opening' || surfacePhase.value === 'ready') {
          hide(lastShownSession || prev || '');
        }
        lastVisible = false;
        surfaceVisible.value = false;
        lastRectKey = '';
        syncNow();
      },
      { flush: 'post' },
    );
  }

  if (opts.getTabId) {
    // 活动标签切换：必须先收起旧的可见表面（hide），再按新 tab_id 走 open 重新显示——
    // 不能走 set_bounds（后端活动标签仍然是旧标签，且新标签可能还没有控件）。
    watch(
      () => opts.getTabId?.() ?? '',
      () => {
        if (disposed) return;
        if (lastVisible || surfacePhase.value === 'opening' || surfacePhase.value === 'ready') {
          hide();
        }
        lastVisible = false;
        surfaceVisible.value = false;
        lastRectKey = '';
        syncNow();
      },
      { flush: 'post' },
    );
  }

  if (opts.getResyncKey) {
    watch(
      () => opts.getResyncKey?.() ?? 0,
      () => {
        if (disposed) return;
        if (!lastVisible && opts.isActive()) {
          syncNow();
        }
      },
      { flush: 'post' },
    );
  }

  return {
    surfaceVisible,
    occluded,
    surfacePhase,
    surfaceGeneration,
    syncNow,
    forceResync,
    navigate,
    request,
    noteHostState,
  };
}
