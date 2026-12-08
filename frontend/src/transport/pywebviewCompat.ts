import {
  callDesktopHost,
  getNativeHostPywebview,
  hasWebView2Host,
  isDesktopShell,
  isHostWindowMethod,
  setNativeHostBridge,
} from './desktopHost';
import { callRpc, connectLocalWs } from './wsClient';

let shimReadyDispatched = false;
let wsReady = false;
let nativeCaptureBound = false;

function dispatchShimReady(): void {
  shimReadyDispatched = true;
  let ev: Event;
  try {
    ev = new Event('pywebviewready');
  } catch {
    ev = document.createEvent('Event');
    ev.initEvent('pywebviewready', false, false);
  }
  (ev as any).__ycShim = true;
  window.dispatchEvent(ev);
}

export function installHybridPywebviewProxy(): void {
  const apiProxy = new Proxy(
    {},
    {
      get(_target, prop) {
        if (typeof prop !== 'string') return undefined;
        if (isHostWindowMethod(prop)) {
          return (...args: unknown[]) => callDesktopHost(prop, args);
        }
        return (...args: unknown[]) => callRpc(prop, args);
      },
    },
  );
  // 绝不能覆盖掉 pywebview api.js 预先注入的 _createApi / _checkValue /
  // _jsApiCallback / _returnValuesCallbacks，否则 finish.js 执行时会崩溃。
  const hostPw = getNativeHostPywebview();
  if (hostPw) {
    hostPw.api = apiProxy as any;
    hostPw.__ycShim = true;
    (window as any).pywebview = hostPw;
    return;
  }
  const existing = (window as any).pywebview;
  if (existing && typeof existing === 'object') {
    existing.api = apiProxy;
    existing.__ycShim = true;
    existing._returnValuesCallbacks = existing._returnValuesCallbacks || {};
    return;
  }
  (window as any).pywebview = {
    api: apiProxy,
    __ycShim: true,
    _returnValuesCallbacks: {},
  };
}

export function bootstrapTransport(options?: { force?: boolean }): void {
  if (typeof window === 'undefined') return;
  const metaEnv = (import.meta as any).env;
  if (!options?.force && (metaEnv?.MODE === 'test' || metaEnv?.VITEST)) return;

  if (
    (window as any).__ycMobileShimLoaded ||
    (window as any).__ycRemoteBridge ||
    (window as any).__ycRelayDevice
  ) {
    return;
  }

  const existingPw = (window as any).pywebview;
  // 云中转 / 旧 LAN mobile-shim 已安装则不重复接管
  if (existingPw?.__ycShim) return;
  // 完整旧版 pywebview 全量桥（存在 get_initial_state）不接管
  if (existingPw?.api && typeof existingPw.api.get_initial_state === 'function') return;

  (window as any).__ycTransportActive = true;
  if (hasWebView2Host()) {
    isDesktopShell.value = true;
  }

  if (existingPw?.api) {
    setNativeHostBridge(existingPw);
  }

  if (!nativeCaptureBound) {
    nativeCaptureBound = true;
    window.addEventListener(
      'pywebviewready',
      (ev: Event) => {
        if ((ev as any)?.__ycShim) return;
        const pw = (window as any).pywebview;
        if (pw?.api && typeof pw.api.get_initial_state === 'function') {
          return;
        }
        if (pw?.api && !pw.__ycShim) {
          setNativeHostBridge(pw);
        }
        if (!wsReady) {
          if (typeof ev.stopImmediatePropagation === 'function') {
            ev.stopImmediatePropagation();
          }
          return;
        }
        installHybridPywebviewProxy();
        if (shimReadyDispatched && typeof ev.stopImmediatePropagation === 'function') {
          ev.stopImmediatePropagation();
        }
      },
      true,
    );
  }

  connectLocalWs(() => {
    wsReady = true;
    installHybridPywebviewProxy();
    dispatchShimReady();
  });
}
