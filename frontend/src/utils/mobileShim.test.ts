import fs from 'node:fs';
import path from 'node:path';
// @ts-expect-error jsdom has no bundled TypeScript declarations in devDependencies
import { JSDOM } from 'jsdom';
import { describe, expect, it, vi } from 'vitest';

const SHIM_PATH = path.resolve(__dirname, '../../mobile-shim.js');
const REMOTE_WINDOW_PATH = path.resolve(__dirname, '../../../core/remote_window.py');

function loadShimSource(): string {
  return fs.readFileSync(SHIM_PATH, 'utf-8');
}

function loadHostPatchSource(): string {
  const pySrc = fs.readFileSync(REMOTE_WINDOW_PATH, 'utf-8');
  const match = pySrc.match(/_HOST_WINDOW_BRIDGE_PATCH_JS = """([\s\S]*?)"""/);
  if (!match) {
    throw new Error('Could not extract _HOST_WINDOW_BRIDGE_PATCH_JS from core/remote_window.py');
  }
  return match[1];
}

function createFakeWebSocketClass() {
  const instances: Array<{
    url: string;
    readyState: number;
    sent: string[];
    onopen: (() => void) | null;
    onmessage: ((ev: { data: string }) => void) | null;
    onclose: ((ev: { code?: number }) => void) | null;
    onerror: (() => void) | null;
    send: (data: string) => void;
    close: () => void;
  }> = [];

  class FakeWebSocket {
    url: string;
    readyState = 0;
    sent: string[] = [];
    onopen: (() => void) | null = null;
    onmessage: ((ev: { data: string }) => void) | null = null;
    onclose: ((ev: { code?: number }) => void) | null = null;
    onerror: (() => void) | null = null;

    constructor(url: string) {
      this.url = url;
      instances.push(this);
    }

    send(data: string) {
      this.sent.push(data);
    }

    close() {
      this.readyState = 3;
    }
  }

  return { FakeWebSocket, instances };
}

function installNativePywebview(
  win: any,
  postMessage: (msg: unknown) => void,
  dispatchReady = true,
) {
  win.chrome = { webview: { postMessage } };
  // Simulate pywebview/js/api.js runtime relying on window.pywebview.*
  win.pywebview = {
    platform: 'edgechromium',
    _returnValuesCallbacks: {} as Record<string, Record<string, (ret: any) => void>>,
    stringify: (obj: unknown) => JSON.stringify(obj),
    _checkValue(funcName: string, resolve: (v: any) => void, reject: (e: any) => void, id: string) {
      win.pywebview._returnValuesCallbacks[funcName][id] = (returnObj: any) => {
        delete win.pywebview._returnValuesCallbacks[funcName][id];
        if (returnObj.isError) {
          const pyError = JSON.parse(returnObj.value);
          const error = new Error(pyError.message);
          error.name = pyError.name;
          reject(error);
          return;
        }
        resolve(JSON.parse(returnObj.value));
      };
    },
    _jsApiCallback(funcName: string, params: unknown, id: string) {
      return win.chrome.webview.postMessage([
        funcName,
        win.pywebview.stringify(params),
        id,
      ]);
    },
    api: {} as Record<string, (...args: unknown[]) => Promise<unknown>>,
  };

  for (const funcName of [
    'is_remote_host_shell',
    'window_minimize',
    'window_toggle_maximize',
    'window_native_maximize',
    'window_close',
    'window_confirm_close',
    'window_is_maximized',
    'window_begin_drag',
    'window_begin_resize',
    'set_titlebar_theme',
  ]) {
    win.pywebview._returnValuesCallbacks[funcName] = {};
    win.pywebview.api[funcName] = function (...args: unknown[]) {
      const id = 'cb-' + Math.random().toString(36).slice(2);
      const promise = new Promise((resolve, reject) => {
        win.pywebview._checkValue(funcName, resolve, reject, id);
      });
      win.pywebview._jsApiCallback(funcName, args, id);
      return promise;
    };
  }

  if (dispatchReady) {
    win.dispatchEvent(new win.CustomEvent('pywebviewready'));
  }
}

describe('mobile-shim hybrid pywebview bridge', () => {
  it('preserves native pywebview runtime when WS connects before pywebview injection', async () => {
    const dom = new JSDOM('<!doctype html><html><head></head><body></body></html>', {
      url: 'http://192.168.1.22:54321/?token=tok&remote_peer=PeerB',
      runScripts: 'outside-only',
    });
    const win = dom.window as any;
    const { FakeWebSocket, instances } = createFakeWebSocketClass();
    win.WebSocket = FakeWebSocket;
    const postMessage = vi.fn();

    win.eval(loadShimSource());
    expect(win.__ycMobileShimLoaded).toBe(true);
    expect(instances).toHaveLength(1);
    const ws = instances[0];
    ws.readyState = 1;
    ws.onopen?.();

    // Native pywebview injects after WS is already open
    installNativePywebview(win, postMessage, true);

    expect(typeof win.pywebview._checkValue).toBe('function');
    expect(typeof win.pywebview._jsApiCallback).toBe('function');

    const dragPromise = win.pywebview.api.window_begin_drag();
    expect(postMessage).toHaveBeenCalledTimes(1);
    const [funcName, serializedParams, id] = postMessage.mock.calls[0][0];
    expect(funcName).toBe('window_begin_drag');
    expect(serializedParams).toBe('[]');

    // Only the initial auth frame was sent over WS (not window_begin_drag)
    expect(ws.sent).toHaveLength(1);

    win.pywebview._returnValuesCallbacks[funcName][id]({
      value: JSON.stringify({ ok: true }),
    });
    await expect(dragPromise).resolves.toEqual({ ok: true });

    // Non-host methods still route over WS RPC
    const statePromise = win.pywebview.api.get_initial_state();
    expect(ws.sent).toHaveLength(2);
    const rpcReq = JSON.parse(ws.sent[1]);
    expect(rpcReq.method).toBe('get_initial_state');
    ws.onmessage?.({ data: JSON.stringify({ id: rpcReq.id, result: { ok: true } }) });
    await expect(statePromise).resolves.toEqual({ ok: true });
  });

  it('preserves native pywebview runtime when pywebview injects before WS opens', async () => {
    const dom = new JSDOM('<!doctype html><html><head></head><body></body></html>', {
      url: 'http://192.168.1.22:54321/?token=tok&remote_peer=PeerB',
      runScripts: 'outside-only',
    });
    const win = dom.window as any;
    const { FakeWebSocket, instances } = createFakeWebSocketClass();
    win.WebSocket = FakeWebSocket;
    const postMessage = vi.fn();

    installNativePywebview(win, postMessage, true);
    win.eval(loadShimSource());

    const ws = instances[0];
    ws.readyState = 1;
    ws.onopen?.();

    expect(typeof win.pywebview._checkValue).toBe('function');
    const resizePromise = win.pywebview.api.window_begin_resize('right');
    expect(postMessage).toHaveBeenCalledTimes(1);
    const [funcName, serializedParams, id] = postMessage.mock.calls[0][0];
    expect(funcName).toBe('window_begin_resize');
    expect(serializedParams).toBe('["right"]');
    expect(ws.sent).toHaveLength(1);

    win.pywebview._returnValuesCallbacks[funcName][id]({
      value: JSON.stringify({ ok: true }),
    });
    await expect(resizePromise).resolves.toEqual({ ok: true });

    const statePromise = win.pywebview.api.get_initial_state();
    expect(ws.sent).toHaveLength(2);
    const rpcReq = JSON.parse(ws.sent[1]);
    ws.onmessage?.({ data: JSON.stringify({ id: rpcReq.id, result: { sessions: [] } }) });
    await expect(statePromise).resolves.toEqual({ sessions: [] });
  });

  it('host self-healing patch restores drag/resize when peer serves broken shim without _checkValue', async () => {
    const dom = new JSDOM('<!doctype html><html><head></head><body></body></html>', {
      url: 'http://192.168.1.22:54321/?token=tok&remote_peer=PeerB',
      runScripts: 'outside-only',
    });
    const win = dom.window as any;
    const postMessage = vi.fn();
    const rpcMock = vi.fn().mockResolvedValue({ ok: true, from: 'ws' });
    win.chrome = { webview: { postMessage } };

    const installBrokenShim = () => {
      const brokenApiProxy = new Proxy(
        {},
        {
          get(_target, prop) {
            if (typeof prop !== 'string') return undefined;
            if (prop === 'window_begin_drag') {
              // Simulates old shim calling hostApi.window_begin_drag when window.pywebview._checkValue was wiped
              return () => win.pywebview._checkValue('window_begin_drag');
            }
            return (...args: unknown[]) => rpcMock(prop, args);
          },
        },
      );
      win.pywebview = { api: brokenApiProxy, __ycShim: true };
    };

    installBrokenShim();
    win.eval(loadHostPatchSource());

    const dragPromise = win.pywebview.api.window_begin_drag();
    expect(postMessage).toHaveBeenCalledTimes(1);
    const [dragFn, dragArgs, dragId] = postMessage.mock.calls[0][0];
    expect(dragFn).toBe('window_begin_drag');
    expect(dragArgs).toBe('[]');
    win.pywebview._returnValuesCallbacks[dragFn][dragId]({
      value: JSON.stringify({ ok: true }),
    });
    await expect(dragPromise).resolves.toEqual({ ok: true });

    const resizePromise = win.pywebview.api.window_begin_resize('bottom_right');
    expect(postMessage).toHaveBeenCalledTimes(2);
    const [resFn, resArgs, resId] = postMessage.mock.calls[1][0];
    expect(resFn).toBe('window_begin_resize');
    expect(resArgs).toBe('["bottom_right"]');
    win.pywebview._returnValuesCallbacks[resFn][resId]({
      value: JSON.stringify({ ok: true }),
    });
    await expect(resizePromise).resolves.toEqual({ ok: true });

    await expect(win.pywebview.api.get_initial_state('arg1')).resolves.toEqual({
      ok: true,
      from: 'ws',
    });
    expect(rpcMock).toHaveBeenCalledWith('get_initial_state', ['arg1']);

    // Simulate WS reconnect recreating broken window.pywebview and firing pywebviewready
    installBrokenShim();
    win.dispatchEvent(new win.Event('pywebviewready'));

    const drag2 = win.pywebview.api.window_begin_drag();
    expect(postMessage).toHaveBeenCalledTimes(3);
    const [drag2Fn, , drag2Id] = postMessage.mock.calls[2][0];
    win.pywebview._returnValuesCallbacks[drag2Fn][drag2Id]({
      value: JSON.stringify({ ok: true }),
    });
    await expect(drag2).resolves.toEqual({ ok: true });
  });
});
