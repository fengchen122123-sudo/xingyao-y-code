import { ref } from 'vue';
import type { HostWindowMethod } from './types';

export const HOST_WINDOW_METHODS: ReadonlySet<HostWindowMethod> = new Set<HostWindowMethod>([
  'window_minimize',
  'window_toggle_maximize',
  'window_native_maximize',
  'window_close',
  'window_confirm_close',
  'window_is_maximized',
  'window_begin_drag',
  'window_begin_resize',
  'set_titlebar_theme',
]);

type HostApiRecord = Record<string, (...args: unknown[]) => Promise<unknown>>;

let nativeHostPywebview: { api?: HostApiRecord; __ycShim?: boolean } | null = null;
let nativeHostApi: HostApiRecord | null = null;

export function hasWebView2Host(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof (window as any).chrome?.webview?.postMessage === 'function'
  );
}

export const isDesktopShell = ref(hasWebView2Host());

export function isHostWindowMethod(method: string): method is HostWindowMethod {
  return HOST_WINDOW_METHODS.has(method as HostWindowMethod);
}

export function setNativeHostBridge(
  pwObj: { api?: HostApiRecord; __ycShim?: boolean } | null | undefined,
): boolean {
  if (!pwObj || !pwObj.api || pwObj.__ycShim) return false;
  // 若已有完整的旧版全量桥（非瘦身 WindowHostApi），不接管
  if (typeof pwObj.api.get_initial_state === 'function') {
    isDesktopShell.value = true;
    return false;
  }
  const hasAnyWindowMethod = Array.from(HOST_WINDOW_METHODS).some(
    (m) => typeof pwObj.api?.[m] === 'function',
  );
  if (!hasAnyWindowMethod) return false;
  nativeHostPywebview = pwObj;
  nativeHostApi = pwObj.api;
  isDesktopShell.value = true;
  return true;
}

export function getNativeHostPywebview() {
  return nativeHostPywebview;
}

export function getNativeHostApi() {
  return nativeHostApi;
}

export function resetDesktopHostForTest() {
  nativeHostPywebview = null;
  nativeHostApi = null;
  isDesktopShell.value = hasWebView2Host();
}

function invokeWebView2Direct(method: HostWindowMethod, args: unknown[]): Promise<unknown> {
  return new Promise((resolve, reject) => {
    const webviewBridge = (window as any).chrome?.webview;
    if (!webviewBridge || typeof webviewBridge.postMessage !== 'function') {
      reject(new Error('Host WebView2 bridge unavailable'));
      return;
    }
    const pw = ((window as any).pywebview = (window as any).pywebview || {});
    pw._returnValuesCallbacks = pw._returnValuesCallbacks || {};
    pw._returnValuesCallbacks[method] = pw._returnValuesCallbacks[method] || {};
    const id = String(Math.random()).substring(2);
    pw._returnValuesCallbacks[method][id] = (returnObj: { value?: string; isError?: boolean }) => {
      delete pw._returnValuesCallbacks[method][id];
      if (returnObj && returnObj.isError) {
        let pyError: { message?: string; name?: string; stack?: string } = {};
        try {
          pyError = JSON.parse(returnObj.value || '{}');
        } catch {
          // ignore
        }
        const error = new Error(pyError.message || 'Host call failed');
        if (pyError.name) error.name = pyError.name;
        if (pyError.stack) error.stack = pyError.stack;
        reject(error);
        return;
      }
      try {
        resolve(JSON.parse(returnObj ? returnObj.value || 'null' : 'null'));
      } catch (err) {
        reject(err);
      }
    };
    let serialized = '[]';
    try {
      serialized = JSON.stringify(args || []);
    } catch {
      serialized = '[]';
    }
    webviewBridge.postMessage([method, serialized, id]);
  });
}

export function callDesktopHost(method: HostWindowMethod, args: unknown[] = []): Promise<unknown> {
  const fn = nativeHostApi?.[method];
  if (typeof fn === 'function') {
    return Promise.resolve(fn.apply(nativeHostApi, args));
  }
  if (hasWebView2Host()) {
    return invokeWebView2Direct(method, args);
  }
  if (method === 'window_is_maximized') {
    return Promise.resolve({ ok: true, maximized: false });
  }
  return Promise.resolve({ ok: false, error: 'host window unavailable' });
}
