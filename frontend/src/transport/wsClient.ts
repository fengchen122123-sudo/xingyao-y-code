import { ref } from 'vue';
import { isDesktopShell } from './desktopHost';
import type { ClientTrustLevel, HelloPayload, RpcOptions, TransportCapabilities } from './types';

const DEFAULT_RPC_TIMEOUT_MS = 30000;
const NO_TIMEOUT_METHODS = new Set([
  'select_workspace_folder',
  'pick_folder_dialog',
  'pick_files',
  'pick_workflow_files',
  'import_gui_theme',
  'export_gui_theme',
  'import_gui_theme_image',
  'pick_background_video',
  'pick_background_output_dir',
  'save_media_image',
  'snip_save_image',
  'screen_snip_start',
  'browser_pane_automation_endpoint',
]);
const PING_INTERVAL_MS = 15000;
const LOCAL_BACKOFF_MS = [250, 500, 1000, 2000];

export const wsConnected = ref(false);
export const helloReceived = ref(false);
export const clientTrust = ref<ClientTrustLevel>('local_trusted');
export const capabilities = ref<TransportCapabilities>({
  local_os_dialogs: true,
  embedded_browser: false,
  screen_snip: true,
  desktop_pet: true,
  http_upload: true,
});

interface PendingCall {
  resolve: (value: unknown) => void;
  reject: (reason?: unknown) => void;
  timer: ReturnType<typeof setTimeout> | null;
}

let localToken = '';
let ws: WebSocket | null = null;
let seq = 0;
let lastSeq = 0;
let bootId = '';
let resyncing = false;
let pausedSeq = 0;
let held: any[] = [];
let seen: Record<string, boolean> = {};
let refetchOnce = false;
let hadConnection = false;
let reconnectAttempt = 0;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
let pingTimer: ReturnType<typeof setInterval> | null = null;
let stopped = false;
let onOpenCallback: (() => void) | null = null;
const pending = new Map<number, PendingCall>();

export function extractAndStripLocalToken(): string {
  if (typeof window === 'undefined') return '';
  try {
    const params = new URLSearchParams(window.location.search || '');
    const tok = params.get('local_token') || '';
    const fastOpen = params.get('fast_open') || '';
    if (fastOpen === '1') {
      (window as any).__ycFastOpen = true;
    }
    if (tok) {
      localToken = tok;
    }
    if (tok || fastOpen) {
      params.delete('local_token');
      params.delete('fast_open');
      const rest = params.toString();
      const cleanUrl =
        (window.location.pathname || '/') +
        (rest ? `?${rest}` : '') +
        (window.location.hash || '');
      if (window.history && typeof window.history.replaceState === 'function') {
        window.history.replaceState(null, '', cleanUrl);
      }
      if (tok && typeof fetch === 'function') {
        void fetch('/auth/session', {
          method: 'GET',
          headers: { 'X-YC-Token': tok },
          credentials: 'same-origin',
        }).catch(() => {});
      }
    }
  } catch {
    // 忽略异常，保留内存已有 token
  }
  return localToken;
}

export function getLocalToken(): string {
  return localToken;
}

export function buildLocalWsUrl(): string {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${window.location.host}/ws`;
}

function turnIsTerminal(snapshot: any): boolean {
  if (!snapshot || typeof snapshot !== 'object') return false;
  const status = snapshot.status || snapshot.state || '';
  return (
    status === 'completed' ||
    status === 'cancelled' ||
    status === 'canceled' ||
    status === 'error' ||
    status === 'failed' ||
    status === 'stopped' ||
    status === 'interrupted'
  );
}

function dispatchBridgeEvent(msg: any): void {
  const handler = (window as any).onBridgeEvent;
  if (typeof handler === 'function') {
    handler(msg);
  }
}

function acceptFrame(msg: any): void {
  const frameSeq = typeof msg?.seq === 'number' ? msg.seq : null;
  if (frameSeq !== null) {
    const key = `${bootId || ''}:${frameSeq}`;
    if (seen[key]) return;
    seen[key] = true;
    if (frameSeq > lastSeq) lastSeq = frameSeq;
  }
  if (resyncing) {
    held.push(msg);
    return;
  }
  dispatchBridgeEvent(msg);
}

function beginResync(): void {
  resyncing = true;
  held = [];
  pausedSeq = lastSeq;
  callRpc('get_initial_state', []).then(
    (state: any) => {
      window.dispatchEvent(new CustomEvent('yc-initial-state', { detail: state }));
      const batch = held;
      held = [];
      resyncing = false;
      const snapshots = (state && state.active_turn_snapshots) || {};
      let terminal = false;
      if (snapshots && typeof snapshots === 'object') {
        for (const name of Object.keys(snapshots)) {
          if (turnIsTerminal(snapshots[name])) terminal = true;
        }
      }
      let uncertain = false;
      for (const frame of batch) {
        if (typeof frame.seq === 'number' && frame.seq <= pausedSeq) continue;
        if ((frame.type === 'token_delta' || frame.type === 'thinking_delta') && terminal) continue;
        if ((frame.type === 'token_delta' || frame.type === 'thinking_delta') && !state) {
          uncertain = true;
          continue;
        }
        dispatchBridgeEvent(frame);
      }
      if (uncertain && !refetchOnce) {
        refetchOnce = true;
        beginResync();
      }
    },
    () => {
      resyncing = false;
      held = [];
    },
  );
}

function clearPingTimer(): void {
  if (pingTimer !== null) {
    clearInterval(pingTimer);
    pingTimer = null;
  }
}

function startPingTimer(): void {
  clearPingTimer();
  pingTimer = setInterval(() => {
    if (ws && ws.readyState === 1) {
      try {
        ws.send(JSON.stringify({ type: 'ping' }));
      } catch {
        // 忽略发送异常，由 onclose 处理重连
      }
    }
  }, PING_INTERVAL_MS);
}

function applyHello(data: HelloPayload | undefined): void {
  if (!data || typeof data !== 'object') return;
  if (data.boot_id) bootId = data.boot_id;
  if (data.trust === 'local_trusted' || data.trust === 'remote_restricted') {
    clientTrust.value = data.trust;
  }
  if (data.capabilities && typeof data.capabilities === 'object') {
    capabilities.value = {
      ...capabilities.value,
      ...data.capabilities,
    };
  }
  helloReceived.value = true;
}

export function callRpc(method: string, args: unknown[] = [], opts?: RpcOptions): Promise<unknown> {
  return new Promise((resolve, reject) => {
    if (!ws || ws.readyState !== 1) {
      reject(new Error('连接未就绪'));
      return;
    }
    const id = ++seq;
    const timeoutMs =
      opts?.timeoutMs !== undefined
        ? opts.timeoutMs
        : NO_TIMEOUT_METHODS.has(method)
          ? 0
          : DEFAULT_RPC_TIMEOUT_MS;
    const timer =
      timeoutMs > 0
        ? setTimeout(() => {
            if (!pending.has(id)) return;
            pending.delete(id);
            reject(new Error(`请求超时: ${method}`));
          }, timeoutMs)
        : null;
    pending.set(id, { resolve, reject, timer });
    try {
      ws.send(JSON.stringify({ method, args, id }));
    } catch (err) {
      pending.delete(id);
      if (timer) clearTimeout(timer);
      reject(err);
    }
  });
}

export function connectLocalWs(onOpen?: () => void): void {
  stopped = false;
  if (onOpen) onOpenCallback = onOpen;
  if (reconnectTimer !== null) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  extractAndStripLocalToken();
  const socket = new WebSocket(buildLocalWsUrl());
  ws = socket;

  socket.onopen = () => {
    const auth: Record<string, unknown> = {
      token: localToken,
      client_kind: isDesktopShell.value ? 'desktop_shell' : 'local_browser',
    };
    if (bootId) {
      auth.last_boot_id = bootId;
      auth.last_seq = lastSeq;
    } else if (hadConnection) {
      auth.last_seq = lastSeq;
    }
    hadConnection = true;
    reconnectAttempt = 0;
    wsConnected.value = true;
    socket.send(JSON.stringify(auth));
    startPingTimer();
    if (onOpenCallback) onOpenCallback();
  };

  socket.onmessage = (event: MessageEvent) => {
    let msg: any;
    try {
      msg = JSON.parse(String(event.data));
    } catch {
      return;
    }
    if (msg && typeof msg.id !== 'undefined') {
      const p = pending.get(msg.id);
      if (p) {
        pending.delete(msg.id);
        if (p.timer) clearTimeout(p.timer);
        if (msg.error) {
          p.reject(new Error(String(msg.error)));
        } else {
          p.resolve(msg.result);
        }
      }
      return;
    }
    if (!msg || !msg.type) return;
    if (msg.type === 'pong') return;
    if (msg.type === 'hello') {
      applyHello(msg.data);
      return;
    }
    if (msg.type === 'seq_reset') {
      if (msg.data?.boot_id) bootId = msg.data.boot_id;
      lastSeq = 0;
      seen = {};
      if (msg.data?.resync_required) beginResync();
      return;
    }
    if (msg.type === 'replay') {
      const frames = Array.isArray(msg.frames) ? msg.frames : [];
      for (const rawItem of frames) {
        let item = rawItem;
        if (typeof item === 'string') {
          try {
            item = JSON.parse(item);
          } catch {
            item = null;
          }
        }
        if (item && typeof item === 'object' && item.type) {
          acceptFrame(item);
        }
      }
      return;
    }
    if (msg.type === 'resync_required') {
      if (msg.data?.boot_id) bootId = msg.data.boot_id;
      lastSeq = 0;
      seen = {};
      beginResync();
      return;
    }
    acceptFrame(msg);
  };

  socket.onclose = (event: CloseEvent) => {
    clearPingTimer();
    wsConnected.value = false;
    helloReceived.value = false;
    pending.forEach((item) => {
      if (item.timer) clearTimeout(item.timer);
      item.reject(new Error('连接已断开'));
    });
    pending.clear();
    if (stopped) return;
    if (event && event.code === 4401) {
      window.dispatchEvent(new CustomEvent('yc-pair-invalid'));
      return;
    }
    const delay = LOCAL_BACKOFF_MS[Math.min(reconnectAttempt, LOCAL_BACKOFF_MS.length - 1)];
    reconnectAttempt += 1;
    reconnectTimer = setTimeout(() => {
      if (!stopped) connectLocalWs();
    }, delay);
  };

  socket.onerror = () => {};
}

export function disconnectLocalWs(): void {
  stopped = true;
  clearPingTimer();
  if (reconnectTimer !== null) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (ws) {
    try {
      ws.close();
    } catch {
      // ignore
    }
    ws = null;
  }
  pending.forEach((item) => {
    if (item.timer) clearTimeout(item.timer);
    item.reject(new Error('连接已关闭'));
  });
  pending.clear();
  wsConnected.value = false;
  helloReceived.value = false;
}

export function resetWsClientForTest(): void {
  disconnectLocalWs();
  localToken = '';
  seq = 0;
  lastSeq = 0;
  bootId = '';
  resyncing = false;
  pausedSeq = 0;
  held = [];
  seen = {};
  refetchOnce = false;
  hadConnection = false;
  reconnectAttempt = 0;
  onOpenCallback = null;
  clientTrust.value = 'local_trusted';
  capabilities.value = {
    local_os_dialogs: true,
    embedded_browser: false,
    screen_snip: true,
    desktop_pet: true,
    http_upload: true,
  };
}
