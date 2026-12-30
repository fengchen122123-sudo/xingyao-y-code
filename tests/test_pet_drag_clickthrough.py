from __future__ import annotations

import json
import subprocess
from pathlib import Path


def _run_renderer_harness() -> dict:
    renderer = Path.cwd() / "pets" / "xingyao_pet" / "src" / "renderer" / "renderer.js"
    config = Path.cwd() / "pets" / "xingyao_pet" / "src" / "renderer" / "config.json"
    assert renderer.is_file()
    assert config.is_file()

    js = r"""
const fs = require("fs");
const vm = require("vm");
const rendererPath = process.argv[1];
const configPath = process.argv[2];

function makeClassList() {
  const set = new Set();
  return {
    add: (...c) => c.forEach((x) => set.add(x)),
    remove: (...c) => c.forEach((x) => set.delete(x)),
    toggle: (c, force) => {
      const on = force === undefined ? !set.has(c) : !!force;
      if (on) set.add(c); else set.delete(c);
      return on;
    },
    contains: (c) => set.has(c),
  };
}

const docListeners = {};
const winListeners = {};
const throughCalls = [];
const moveCalls = [];
let settingsRequested = false;

const frameEl = {
  src: "",
  complete: true,
  naturalWidth: 512,
  naturalHeight: 512,
  crossOrigin: "",
  classList: makeClassList(),
  getBoundingClientRect: () => ({ left: 0, top: 56, width: 160, height: 160 }),
};
function makeEl() {
  return { classList: makeClassList(), textContent: "", offsetWidth: 0, style: {} };
}
const els = { stage: makeEl(), breath: makeEl(), frame: frameEl, bubble: makeEl() };

let drawnSrc = "";
function makeCanvas() {
  return {
    width: 0,
    height: 0,
    getContext: () => ({
      drawImage: (img) => { drawnSrc = String((img && img.src) || ""); },
      getImageData: (x, y, w, h) => {
        const data = new Uint8ClampedArray(w * h * 4);
        // drag 姿势帧比 idle 窄：只有 drag 帧在中心区域是透明的，模拟真实素材的差异
        if (!drawnSrc.includes("/drag/")) {
          for (let yy = 100; yy < 412; yy++) {
            for (let xx = 100; xx < 412; xx++) data[(yy * w + xx) * 4 + 3] = 255;
          }
        }
        return { data };
      },
    }),
  };
}

class FakeImage {
  constructor() {
    this.crossOrigin = "";
    this.onload = null;
    this.onerror = null;
    this.naturalWidth = 0;
    this.naturalHeight = 0;
    this._src = "";
  }
  set src(v) {
    this._src = v;
    queueMicrotask(() => {
      this.naturalWidth = 512;
      this.naturalHeight = 512;
      if (this.onload) this.onload();
    });
  }
  get src() { return this._src; }
}

const petAPI = {
  rendererReady() {},
  rendererError() {},
  moveBy: (dx, dy) => moveCalls.push([dx, dy]),
  getMoveBounds: () => Promise.resolve({ win: { x: 0, y: 0, width: 160, height: 216 }, work: { x: 0, y: 0, width: 1920, height: 1040 } }),
  setSize() {},
  applyClickThrough: (on) => throughCalls.push(!!on),
  getSettings: () => {
    settingsRequested = true;
    return Promise.resolve({ clickThrough: true, quiet: false, animate: true });
  },
  onClickThroughChanged() {},
  getOnboarded: () => Promise.resolve(true),
  markOnboarded() {},
  onQuietChanged() {},
  onAnimateChanged() {},
  contextMenu() {},
  onPetSleep() {},
  getSkin: () => Promise.resolve({
    id: "xingyao",
    name: "星瑶",
    assetsBase: "pet-asset://skin",
    builtinBase: "pet-asset://builtin",
    config: JSON.parse(fs.readFileSync(configPath, "utf8")),
  }),
  onEmote() {},
  onBubble() {},
  onBubbleClear() {},
};

globalThis.document = {
  getElementById: (id) => els[id],
  addEventListener: (t, fn) => { (docListeners[t] = docListeners[t] || []).push(fn); },
  createElement: (tag) => (tag === "canvas" ? makeCanvas() : makeEl()),
  body: { classList: makeClassList() },
  documentElement: { style: { setProperty() {} } },
};
globalThis.window = {
  addEventListener: (t, fn) => { (winListeners[t] = winListeners[t] || []).push(fn); },
  matchMedia: () => ({ matches: false }),
  petAPI,
};
globalThis.Image = FakeImage;
globalThis.fetch = () => Promise.resolve({ ok: false, text: () => Promise.resolve("") });
let rafQueue = [];
globalThis.requestAnimationFrame = (fn) => { rafQueue.push(fn); return rafQueue.length; };
globalThis.setInterval = () => 0;
globalThis.setTimeout = () => 0;

vm.runInThisContext(fs.readFileSync(rendererPath, "utf8"), { filename: "renderer.js" });

function fire(map, type, ev) { (map[type] || []).forEach((fn) => fn(ev)); }
function move(x, y, sx, sy) {
  const ev = { clientX: x, clientY: y, screenX: sx === undefined ? x : sx, screenY: sy === undefined ? y : sy, button: 0 };
  fire(docListeners, "mousemove", ev);
  fire(winListeners, "mousemove", ev);
}
function down(sx, sy) { fire(docListeners, "mousedown", { screenX: sx, screenY: sy, clientX: 80, clientY: 136, button: 0 }); }
function up() { fire(winListeners, "mouseup", {}); }
let fakeNow = 10000;
function stepRaf() { fakeNow += 1000; const q = rafQueue; rafQueue = []; q.forEach((fn) => fn(fakeNow)); }

(async () => {
  for (let i = 0; i < 200 && !settingsRequested; i++) {
    await new Promise((r) => setImmediate(r));
  }
  stepRaf(); // 先跑一帧 tick，让 frameEl.src 指向当前帧（真实环境里 rAF 自动跑）

  // 1) 悬停在宠物本体上：窗口保持可交互
  move(80, 136);
  const afterHover = throughCalls.length;

  // 2) 按住并拖动：超过阈值切到 drag 姿势帧，再补一次 tick 让新帧真的显示出来
  down(500, 500);
  move(80, 136, 520, 500);
  stepRaf();
  move(80, 136, 540, 500);
  const duringDrag = throughCalls.slice(afterHover);

  // 3) 松手：拖动结束，下一次 mousemove 应重新同步穿透状态
  up();
  stepRaf();
  move(80, 136, 560, 500);
  const afterRelease = throughCalls.slice(afterHover + duringDrag.length);

  // 4) 悬停到透明区域 → 窗口切穿透；此时按下并拖动必须在拖动开始瞬间强制恢复可交互
  move(5, 136, 560, 500);
  const beforePress = throughCalls.slice();
  down(600, 500);
  move(5, 136, 620, 500);
  const afterPress = throughCalls.slice(beforePress.length);

  console.log(JSON.stringify({
    afterHover,
    duringDrag,
    afterRelease,
    beforePressTail: beforePress.slice(-1),
    afterPress,
    moveCalls: moveCalls.length,
  }));
})();
"""
    res = subprocess.run(
        ["node", "-e", js, str(renderer), str(config)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_drag_keeps_window_interactive_when_click_through_enabled():
    out = _run_renderer_harness()

    # 悬停本体：首次判定后窗口设为可交互（applyClickThrough(false) 一次）
    assert out["afterHover"] == 1

    # 拖动过程中（姿势帧已经切到 drag）绝不能再把窗口切成鼠标穿透，
    # 否则 mouseup 丢失、mouseleave 提前结束拖动 → 表现为「拖不动」
    assert out["duringDrag"] == []
    assert out["moveCalls"] >= 2

    # 松手后恢复命中检测：下一次 mousemove 重新同步为可交互
    assert out["afterRelease"] == [False]

    # 悬停透明处切成穿透后按下拖动：拖动开始必须强制恢复可交互
    assert out["beforePressTail"] == [True]
    assert out["afterPress"][0] is False
    assert True not in out["afterPress"]
