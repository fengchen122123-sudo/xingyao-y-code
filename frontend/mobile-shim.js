(function () {
  if (
    window.pywebview &&
    window.pywebview.api &&
    typeof window.pywebview.api.get_initial_state === 'function'
  ) {
    return;
  }

  window.__ycMobileShimLoaded = true;

  var hostPywebview =
    window.pywebview && window.pywebview.api && !window.pywebview.__ycShim
      ? window.pywebview
      : null;
  var hostApi = hostPywebview ? hostPywebview.api : null;
  if (hostApi) {
    try {
      delete window.pywebview;
    } catch (_) {
      window.pywebview = undefined;
    }
  }

  var HOST_WINDOW_METHODS = {
    window_minimize: true,
    window_toggle_maximize: true,
    window_native_maximize: true,
    window_close: true,
    window_confirm_close: true,
    window_is_maximized: true,
    window_begin_drag: true,
    window_begin_resize: true,
    set_titlebar_theme: true,
  };
  var wsReady = false;

  var STORAGE_KEY = 'yc-pair-token';
  var REMOTE_PEER_KEY = 'yc-remote-peer';
  var searchParams = new URLSearchParams(window.location.search);
  var urlToken = searchParams.get('token') || '';
  var urlRemotePeer = searchParams.get('remote_peer') || '';
  var token = urlToken;
  var remotePeerName = urlRemotePeer;
  try {
    if (urlToken) {
      window.localStorage.setItem(STORAGE_KEY, urlToken);
    } else {
      token = window.localStorage.getItem(STORAGE_KEY) || '';
    }
  } catch (_) {
    // localStorage 不可用（隐私模式等）：仅本次 URL token 生效
  }
  try {
    if (urlRemotePeer) {
      window.sessionStorage.setItem(REMOTE_PEER_KEY, urlRemotePeer);
    } else {
      remotePeerName = window.sessionStorage.getItem(REMOTE_PEER_KEY) || '';
    }
  } catch (_) {}
  if (remotePeerName) {
    window.__ycRemotePeerName = remotePeerName;
  }
  if (remotePeerName || hostApi) {
    window.__ycRemoteBridge = true;
  }
  // 地址栏清理：token / remote_peer 已写入存储后立即去掉 URL 参数，
  // 避免残留在浏览器历史、截图与分享链接中；保留 path 与 hash。
  if (urlToken || urlRemotePeer) {
    try {
      if (window.history && window.history.replaceState) {
        searchParams.delete('token');
        searchParams.delete('remote_peer');
        var restQuery = searchParams.toString();
        var cleanUrl =
          window.location.pathname +
          (restQuery ? '?' + restQuery : '') +
          window.location.hash;
        window.history.replaceState(null, '', cleanUrl);
      }
    } catch (_) {}
  }

  var shimReadyDispatched = false;
  function dispatchShimReady() {
    shimReadyDispatched = true;
    var ev;
    try {
      ev = new Event('pywebviewready');
    } catch (_) {
      ev = document.createEvent('Event');
      ev.initEvent('pywebviewready', false, false);
    }
    ev.__ycShim = true;
    window.dispatchEvent(ev);
  }

  function installHybridPywebview() {
    var apiProxy = new Proxy(
      {},
      {
        get: function (_target, prop) {
          if (typeof prop !== 'string') return undefined;
          if (
            HOST_WINDOW_METHODS[prop] &&
            hostApi &&
            typeof hostApi[prop] === 'function'
          ) {
            return function () {
              return hostApi[prop].apply(hostApi, arguments);
            };
          }
          return function () {
            return rpc(prop, Array.prototype.slice.call(arguments));
          };
        },
      }
    );
    if (hostPywebview) {
      hostPywebview.api = apiProxy;
      hostPywebview.__ycShim = true;
      window.pywebview = hostPywebview;
    } else {
      window.pywebview = { api: apiProxy, __ycShim: true };
    }
  }

  window.addEventListener(
    'pywebviewready',
    function (ev) {
      if (ev && ev.__ycShim) return;
      var pw = window.pywebview;
      if (pw && pw.api && typeof pw.api.get_initial_state === 'function') {
        return;
      }
      if (pw && pw.api && !pw.__ycShim) {
        hostPywebview = pw;
        hostApi = pw.api;
        window.__ycRemoteBridge = true;
      }
      if (!wsReady) {
        if (ev && typeof ev.stopImmediatePropagation === 'function') {
          ev.stopImmediatePropagation();
        }
        try {
          delete window.pywebview;
        } catch (_) {
          window.pywebview = undefined;
        }
        return;
      }
      installHybridPywebview();
      if (shimReadyDispatched && ev && typeof ev.stopImmediatePropagation === 'function') {
        ev.stopImmediatePropagation();
      }
    },
    true
  );
  var usedToken = token;
  // 云中转的完整桌面 UI / 独立移动端：服务器注入 __ycRelayDevice，直接连网关 relay。
  // 非 relay 页面（如直连 LAN / demo）不会注入 __ycRelayDevice，禁止读取同源遗留的 yc-relay-device。
  // 注入值有一个坑：SPA 子路由刷新时服务端会把路由名当设备号注入（/m/convo）。
  // 设备号是 UUID，注入值不像 UUID 就回退到上次记住的 UUID，否则刷新后连接的是假设备。
  var DEVICE_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
  var isRelayPage = typeof window.__ycRelayDevice === 'string';
  var injectedDevice = isRelayPage ? window.__ycRelayDevice : '';
  var rememberedDevice = '';
  var rememberedPrefix = '';
  if (isRelayPage) {
    try {
      rememberedDevice = window.localStorage.getItem('yc-relay-device') || '';
      rememberedPrefix = window.localStorage.getItem('yc-relay-prefix') || '';
      if (DEVICE_RE.test(injectedDevice)) {
        window.localStorage.setItem('yc-relay-device', injectedDevice);
        rememberedDevice = injectedDevice;
      }
    } catch (_) {}
  }
  var relayDevice = isRelayPage
    ? (DEVICE_RE.test(injectedDevice)
      ? injectedDevice
      : (DEVICE_RE.test(rememberedDevice)
        ? rememberedDevice
        : ((window.location.pathname || '').match(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/i) || [''])[0]))
    : '';
  // 网关可能被反代到子路径（如 /xy/bot/desktop/<设备号> 或刷新后的 /xy/bot/m/convo）：
  // ws 端点必须跟着前缀走，否则固定打根路径 /relay/client 会 404。
  var relayPrefix = '';
  if (relayDevice) {
    var pathname = window.location.pathname || '';
    var relaySegs = pathname.split('/');
    var relayAt = relaySegs.indexOf(relayDevice);
    if (relayAt > 1) {
      relayPrefix = relaySegs.slice(0, relayAt - 1).join('/');
    } else {
      for (var si = 1; si < relaySegs.length; si++) {
        if (relaySegs[si] === 'm' || relaySegs[si] === 'desktop') {
          relayPrefix = relaySegs.slice(0, si).join('/');
          break;
        }
      }
      if (!relayPrefix && rememberedPrefix) relayPrefix = rememberedPrefix;
    }
    try {
      if (DEVICE_RE.test(injectedDevice)) {
        window.localStorage.setItem('yc-relay-prefix', relayPrefix);
      }
    } catch (_) {}
  }
  var wsUrl = (window.location.protocol === 'https:' ? 'wss' : 'ws') + '://' + window.location.host + (relayDevice ? relayPrefix + '/relay/client?device_id=' + encodeURIComponent(relayDevice) : '/');

  var ws = null;
  var seq = 0;
  var lastSeq = 0;
  var bootId = '';
  var sawHello = false;
  var legacy = false;
  var resyncing = false;
  var pausedSeq = 0;
  var held = [];
  var seen = {};
  var refetchOnce = false;
  var hadConnection = false;
  var pending = new Map();

  function isCapacitor() {
    return !!(window.Capacitor && window.Capacitor.isNativePlatform && window.Capacitor.isNativePlatform());
  }

  function watermarkKey() {
    var account = window.__ycAccountId || '';
    var profile = window.__ycProfile || (relayDevice ? 'relay:' + relayDevice : 'lan');
    return 'yc-watermark:' + window.location.origin + '|' + account + '|' + profile;
  }

  function loadWatermark() {
    if (isCapacitor()) return;
    try {
      var raw = window.localStorage.getItem(watermarkKey());
      if (!raw) return;
      var parsed = JSON.parse(raw);
      bootId = parsed.boot_id || '';
      lastSeq = Number(parsed.last_seq) || 0;
    } catch (_) {}
  }

  function saveWatermark() {
    if (isCapacitor() || legacy || (!bootId && !relayDevice)) return;
    try {
      window.localStorage.setItem(watermarkKey(), JSON.stringify({
        boot_id: bootId,
        last_seq: lastSeq,
      }));
    } catch (_) {}
  }

  loadWatermark();

  window.__ycClearTransport = function () {
    bootId = '';
    lastSeq = 0;
    seen = {};
    held = [];
    try { window.localStorage.removeItem(watermarkKey()); } catch (_) {}
    if (ws) {
      try { ws.close(); } catch (_) {}
    }
    pending.forEach(function (item) {
      if (item.timer) clearTimeout(item.timer);
      item.reject(new Error('连接已关闭'));
    });
    pending.clear();
  };

  function rpc(method, args) {
    return new Promise(function (resolve, reject) {
      if (!ws || ws.readyState !== 1) {
        reject(new Error('连接未就绪'));
        return;
      }
      var id = ++seq;
      // 设备离线/对端失联时不能无限等：否则 App 的启动页永远关不掉。
      var timer = setTimeout(function () {
        if (!pending.has(id)) return;
        pending.delete(id);
        reject(new Error('连接超时，电脑可能离线'));
      }, 25000);
      pending.set(id, { resolve: resolve, reject: reject, timer: timer });
      ws.send(JSON.stringify({ method: method, args: args, id: id }));
    });
  }

  function turnIsTerminal(snapshot) {
    if (!snapshot || typeof snapshot !== 'object') return false;
    var status = snapshot.status || snapshot.state || '';
    return status === 'completed' || status === 'cancelled' || status === 'canceled'
      || status === 'error' || status === 'failed' || status === 'stopped'
      || status === 'interrupted';
  }

  function acceptFrame(msg) {
    var frameSeq = typeof msg.seq === 'number' ? msg.seq : null;
    if (frameSeq !== null) {
      var key = (bootId || '') + ':' + frameSeq;
      if (seen[key]) return;
      seen[key] = true;
      if (frameSeq > lastSeq) lastSeq = frameSeq;
      saveWatermark();
    }
    if (resyncing) {
      held.push(msg);
      return;
    }
    if (window.onBridgeEvent) window.onBridgeEvent(msg);
  }

  function beginResync() {
    resyncing = true;
    held = [];
    pausedSeq = lastSeq;
    rpc('get_initial_state', []).then(function (state) {
      window.dispatchEvent(new CustomEvent('yc-initial-state', { detail: state }));
      var batch = held;
      held = [];
      resyncing = false;
      var snapshots = (state && state.active_turn_snapshots) || {};
      var terminal = false;
      if (snapshots && typeof snapshots === 'object') {
        Object.keys(snapshots).forEach(function (name) {
          if (turnIsTerminal(snapshots[name])) terminal = true;
        });
      }
      var uncertain = false;
      batch.forEach(function (frame) {
        if (typeof frame.seq === 'number' && frame.seq <= pausedSeq) return;
        if ((frame.type === 'token_delta' || frame.type === 'thinking_delta') && terminal) return;
        if ((frame.type === 'token_delta' || frame.type === 'thinking_delta') && !state) {
          uncertain = true;
          return;
        }
        if (window.onBridgeEvent) window.onBridgeEvent(frame);
      });
      if (uncertain && !refetchOnce) {
        refetchOnce = true;
        beginResync();
      }
    }, function () {
      resyncing = false;
      held = [];
    });
  }

  function connect() {
    ws = new WebSocket(wsUrl);
    ws.onopen = function () {
      sawHello = false;
      var auth = { token: token };
      if (relayDevice) { auth.device_id = relayDevice; auth.jwt = token; }
      if (bootId && !legacy) {
        auth.last_boot_id = bootId;
        auth.last_seq = lastSeq;
      } else if (hadConnection && !legacy) {
        auth.last_seq = lastSeq;
      }
      hadConnection = true;
      wsReady = true;
      ws.send(JSON.stringify(auth));
      // 就绪后才注入 api，并触发前端等待的 pywebviewready 事件
      installHybridPywebview();
      dispatchShimReady();
    };
    ws.onmessage = function (event) {
      var msg;
      try {
        msg = JSON.parse(event.data);
      } catch (_) {
        return;
      }
      if (msg && typeof msg.id !== 'undefined') {
        var p = pending.get(msg.id);
        if (p) {
          pending.delete(msg.id);
          if (p.timer) clearTimeout(p.timer);
          if (msg.error) {
            p.reject(new Error(msg.error));
          } else {
            p.resolve(msg.result);
          }
        }
      } else if (msg && msg.type) {
        if (msg.type === 'hello') {
          sawHello = true;
          bootId = (msg.data && msg.data.boot_id) || bootId;
          saveWatermark();
          return;
        }
        if (msg.type === 'seq_reset') {
          sawHello = true;
          bootId = (msg.data && msg.data.boot_id) || bootId;
          lastSeq = 0;
          seen = {};
          saveWatermark();
          if (msg.data && msg.data.resync_required) beginResync();
          return;
        }
        if (msg.type === 'replay') {
          sawHello = true;
          var replayFrames = Array.isArray(msg.frames) ? msg.frames : [];
          for (var i = 0; i < replayFrames.length; i++) {
            var item = replayFrames[i];
            if (typeof item === 'string') {
              try { item = JSON.parse(item); } catch (_) { item = null; }
            }
            if (item && typeof item === 'object' && item.type) {
              acceptFrame(item);
            }
          }
          return;
        }
        if (msg.type === 'resync_required' || msg.type === 'device_reset') {
          sawHello = true;
          if (msg.data && msg.data.boot_id) bootId = msg.data.boot_id;
          lastSeq = 0;
          seen = {};
          saveWatermark();
          beginResync();
          return;
        }
        if (msg.type === 'device_online') {
          sawHello = true;
          if (msg.data && msg.data.boot_id) {
            bootId = msg.data.boot_id;
            saveWatermark();
          }
          if (window.onBridgeEvent) {
            window.onBridgeEvent({
              type: 'device_status',
              data: {
                device_id: (msg.data && msg.data.device_id) || relayDevice,
                online: true,
              },
            });
          }
          return;
        }
        if (msg.type === 'device_status') {
          if (window.onBridgeEvent) window.onBridgeEvent(msg);
          return;
        }
        if (!sawHello && !legacy) {
          legacy = true;
          beginResync();
        }
        acceptFrame(msg);
      }
    };
    ws.onclose = function (event) {
      pending.forEach(function (item) {
        if (item.timer) clearTimeout(item.timer);
        item.reject(new Error('连接已断开'));
      });
      pending.clear();
      if (event && event.code === 4401) {
        // 配对失效/被轮换：清掉本地 token（仅当与本次使用的相同，避免误清新 token），
        // 通知前端显示「配对已失效」，并停止重连（空 token 重连只会一直失败）
        try {
          if (window.localStorage.getItem(STORAGE_KEY) === usedToken) {
            window.localStorage.removeItem(STORAGE_KEY);
          }
        } catch (_) {}
        try {
          window.dispatchEvent(new CustomEvent('yc-pair-invalid'));
        } catch (_) {}
        return;
      }
      setTimeout(connect, 2000);
    };
    ws.onerror = function () {};
  }

  connect();
})();
