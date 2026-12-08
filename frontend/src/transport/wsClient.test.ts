import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  callDesktopHost,
  isDesktopShell,
  resetDesktopHostForTest,
  setNativeHostBridge,
} from './desktopHost';
import { bootstrapTransport, installHybridPywebviewProxy } from './pywebviewCompat';
import {
  callRpc,
  capabilities,
  clientTrust,
  connectLocalWs,
  extractAndStripLocalToken,
  getLocalToken,
  helloReceived,
  resetWsClientForTest,
} from './wsClient';

class MockWebSocket {
  static instances: MockWebSocket[] = [];
  readyState = 0;
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  url: string;
  onclose: ((ev: { code: number }) => void) | null = null;
  onerror: (() => void) | null = null;

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  send(payload: string) {
    this.sent.push(payload);
  }

  close() {
    this.readyState = 3;
    this.onclose?.({ code: 1000 });
  }

  triggerOpen() {
    this.readyState = 1;
    this.onopen?.();
  }

  triggerMessage(data: unknown) {
    this.onmessage?.({ data: JSON.stringify(data) });
  }
}

describe('unified wsClient & desktopHost transport', () => {
  const originalWs = globalThis.WebSocket;

  beforeEach(() => {
    MockWebSocket.instances = [];
    (globalThis as any).WebSocket = MockWebSocket as any;
    window.localStorage.clear();
    resetWsClientForTest();
    resetDesktopHostForTest();
  });

  afterEach(() => {
    resetWsClientForTest();
    resetDesktopHostForTest();
    (globalThis as any).WebSocket = originalWs;
    vi.useRealTimers();
  });

  it('extracts local_token into closure and strips URL without touching localStorage', () => {
    delete (window as any).__ycFastOpen;
    window.history.replaceState(null, '', '/?local_token=secret-abc&fast_open=1&foo=1#theme=dark');
    const tok = extractAndStripLocalToken();
    expect(tok).toBe('secret-abc');
    expect(getLocalToken()).toBe('secret-abc');
    expect((window as any).__ycFastOpen).toBe(true);
    expect(window.location.search).toBe('?foo=1');
    expect(window.location.hash).toBe('#theme=dark');
    expect(window.localStorage.length).toBe(0);
  });

  it('routes 9 host window methods to desktopHost and other RPCs to WebSocket', async () => {
    const winMin = vi.fn().mockResolvedValue({ ok: true, min: true });
    const captured = setNativeHostBridge({
      api: {
        window_minimize: winMin,
        window_toggle_maximize: vi.fn(),
        window_native_maximize: vi.fn(),
        window_close: vi.fn(),
        window_confirm_close: vi.fn(),
        window_is_maximized: vi.fn(),
        window_begin_drag: vi.fn(),
        window_begin_resize: vi.fn(),
        set_titlebar_theme: vi.fn(),
      },
    });
    expect(captured).toBe(true);
    expect(isDesktopShell.value).toBe(true);

    connectLocalWs();
    const sock = MockWebSocket.instances[0];
    sock.triggerOpen();
    installHybridPywebviewProxy();

    const minRes = await (window as any).pywebview.api.window_minimize();
    expect(minRes).toEqual({ ok: true, min: true });
    expect(winMin).toHaveBeenCalledOnce();

    const rpcPromise = (window as any).pywebview.api.get_initial_state();
    const sentRpc = JSON.parse(sock.sent[1]);
    expect(sentRpc.method).toBe('get_initial_state');
    sock.triggerMessage({ id: sentRpc.id, result: { ok: true, models: [] } });
    await expect(rpcPromise).resolves.toEqual({ ok: true, models: [] });
  });

  it('updates capabilities from hello and disables timeout for OS dialog methods', async () => {
    vi.useFakeTimers();
    connectLocalWs();
    const sock = MockWebSocket.instances[0];
    sock.triggerOpen();
    expect(helloReceived.value).toBe(false);
    sock.triggerMessage({
      type: 'hello',
      data: {
        boot_id: 'boot-1',
        trust: 'local_trusted',
        capabilities: { embedded_browser: true, local_os_dialogs: true },
      },
    });
    expect(helloReceived.value).toBe(true);
    expect(clientTrust.value).toBe('local_trusted');
    expect(capabilities.value.embedded_browser).toBe(true);

    let settled = false;
    const autoEndpointPromise = callRpc('browser_pane_automation_endpoint', ['s1']);
    const dialogPromise = callRpc('select_workspace_folder', []).then((v) => {
      settled = true;
      return v;
    });
    const folderPromise = callRpc('pick_folder_dialog', []);
    const saveMediaPromise = callRpc('save_media_image', ['http://127.0.0.1/m/a.png']);
    vi.advanceTimersByTime(60000);
    await Promise.resolve();
    expect(settled).toBe(false);

    const findReq = (method: string) =>
      sock.sent.map((s) => JSON.parse(s)).find((m) => m.method === method);
    const reqAuto = findReq('browser_pane_automation_endpoint');
    sock.triggerMessage({ id: reqAuto.id, result: { ok: true, endpoint: 'http://127.0.0.1:9222' } });
    await expect(autoEndpointPromise).resolves.toEqual({ ok: true, endpoint: 'http://127.0.0.1:9222' });
    const req = findReq('select_workspace_folder');
    sock.triggerMessage({ id: req.id, result: { ok: true, path: 'E:\\proj' } });
    await expect(dialogPromise).resolves.toEqual({ ok: true, path: 'E:\\proj' });
    const reqFolder = findReq('pick_folder_dialog');
    sock.triggerMessage({ id: reqFolder.id, result: { ok: true, path: 'E:\\folder' } });
    await expect(folderPromise).resolves.toEqual({ ok: true, path: 'E:\\folder' });
    const reqSaveMedia = findReq('save_media_image');
    sock.triggerMessage({ id: reqSaveMedia.id, result: { ok: true, path: 'E:\\img.png' } });
    await expect(saveMediaPromise).resolves.toEqual({ ok: true, path: 'E:\\img.png' });

    // 普通方法仍遵守超时
    const normalPromise = callRpc('get_sessions', []);
    vi.advanceTimersByTime(31000);
    await expect(normalPromise).rejects.toThrow('请求超时');

    // 断线后 helloReceived 重置为 false
    sock.close();
    expect(helloReceived.value).toBe(false);

    // 无宿主桥时 fallback 返回安全结构
    resetDesktopHostForTest();
    await expect(callDesktopHost('window_is_maximized')).resolves.toEqual({
      ok: true,
      maximized: false,
    });
  });

  it('detects WebView2 host via postMessage and preserves api.js internals in pywebview proxy', async () => {
    const postMessage = vi.fn((msg: [string, string, string]) => {
      const [fn, , id] = msg;
      const cb = (window as any).pywebview._returnValuesCallbacks[fn][id];
      cb({ value: JSON.stringify({ ok: true, maximized: true }), isError: false });
    });
    const createApiStub = vi.fn();
    (window as any).chrome = { webview: { postMessage } };
    (window as any).pywebview = {
      _createApi: createApiStub,
      _returnValuesCallbacks: {},
      api: {},
    };

    resetDesktopHostForTest();
    expect(isDesktopShell.value).toBe(true);

    installHybridPywebviewProxy();
    expect((window as any).pywebview._createApi).toBe(createApiStub);
    expect((window as any).pywebview.__ycShim).toBe(true);

    const res = await callDesktopHost('window_is_maximized', []);
    expect(postMessage).toHaveBeenCalledOnce();
    expect(res).toEqual({ ok: true, maximized: true });

    delete (window as any).chrome;
    delete (window as any).pywebview;
  });

  it('yields in bootstrapTransport when mobile-shim, remote bridge, or relay device is active', () => {
    for (const flag of ['__ycMobileShimLoaded', '__ycRemoteBridge', '__ycRelayDevice'] as const) {
      MockWebSocket.instances = [];
      delete (window as any).__ycTransportActive;
      (window as any)[flag] = flag === '__ycRelayDevice' ? 'dev-123' : true;
      try {
        bootstrapTransport({ force: true });
        expect(MockWebSocket.instances).toHaveLength(0);
        expect((window as any).__ycTransportActive).toBeUndefined();
      } finally {
        delete (window as any)[flag];
      }
    }
  });
});
