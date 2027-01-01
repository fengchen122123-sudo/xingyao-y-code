<template>
  <div id="topbar" data-theme-region="app_header">
    <button
      type="button"
      class="icon-btn no-drag mobile-sidebar-btn"
      data-test="mobile-sidebar-toggle"
      :title="store.sidebarCollapsed ? '打开会话列表' : '收起会话列表'"
      :aria-label="store.sidebarCollapsed ? '打开会话列表' : '收起会话列表'"
      @click="store.toggleSidebar()"
    >
      <AppIcon name="menu" :size="16" :stroke-width="2" />
    </button>
    <div class="logo no-drag" :class="{ docked: !store.sidebarCollapsed && !store.settingsOpen }"
      :style="{ '--sidebar-width': store.sidebarWidth + 'px' }" :title="logoTitle">
      <img
        class="mark"
        id="btn-toggle-side"
        role="button"
        tabindex="0"
        :src="'/icon.png'"
        alt="星瑶Code"
        :title="store.sidebarCollapsed ? '展开侧栏' : '收起侧栏'"
        @click="store.toggleSidebar()"
        @keydown.enter.prevent="store.toggleSidebar()"
        @keydown.space.prevent="store.toggleSidebar()"
      >
      <div style="display:flex;align-items:center;gap:6px">
        <span class="name">星瑶Code</span>
        <span
          v-if="store.isRemoteBridgeClient()"
          data-test="remote-peer-badge"
          title="当前窗口已直连远程节点"
          style="font-size:11px;padding:1px 7px;border-radius:999px;background:var(--accent-soft,rgba(59,130,246,0.14));color:var(--accent,#2563eb);font-weight:600;white-space:nowrap"
        >远程 · {{ store.remotePeerName() || '节点' }}</span>
      </div>
      <div v-if="!store.settingsOpen" class="sidebar-actions">
        <button class="icon-btn" title="搜索会话 (Ctrl+K)" aria-label="搜索会话"
          data-test="btn-search-sessions" @click="store.openSessionSearchModal()">
          <AppIcon name="search" />
        </button>
        <button class="icon-btn" :title="store.sidebarCollapsed ? '展开侧栏' : '收起侧栏'"
          :aria-expanded="!store.sidebarCollapsed" @click="store.toggleSidebar()">
          <AppIcon name="panel-right" style="transform: scaleX(-1)" />
        </button>
      </div>
    </div>

    <div
      class="titlebar-drag"
      @mousedown.left="canDrag($event) && beginDrag($event)"
      @dblclick="canDrag($event) && toggleMaximizeNative()"
    ><slot /></div>

    <button
      v-if="store.updateState.hasUpdate"
      class="update-topbar-btn no-drag"
      :class="{
        'is-downloaded': store.updateState.status === 'downloaded',
        'is-downloading': store.updateState.status === 'downloading'
      }"
      @click="handleUpdateClick"
      :title="topbarUpdateTitle"
    >
      <AppIcon v-if="store.updateState.status === 'downloaded'" name="check-circle" :size="14" />
      <AppIcon v-else name="sparkles" :size="14" />
      <span class="btn-label">{{ topbarUpdateLabel }}</span>
      <span v-if="store.updateState.status === 'downloading'" class="progress-tag">{{ store.updateState.downloadProgress }}%</span>
    </button>

    <button class="icon-btn no-drag" id="btn-terminal" title="切换终端" data-test="btn-terminal" @click="store.toggleTerminalPanel()">
      <AppIcon name="square-terminal" :size="16" :stroke-width="2.25" />
    </button>
    <div ref="themeMenuWrapRef" class="theme-picker-wrap no-drag">
      <button
        class="icon-btn"
        :class="{ active: themeMenuOpen }"
        id="btn-theme"
        type="button"
        title="切换主题"
        aria-label="切换主题"
        aria-haspopup="menu"
        :aria-expanded="themeMenuOpen"
        @click.stop="toggleThemeMenu"
      >
        <AppIcon :name="store.themeLight ? 'sun' : 'moon'" :size="16" :stroke-width="2.25" />
      </button>
      <div
        v-if="themeMenuOpen"
        class="theme-picker-menu"
        role="menu"
        aria-label="选择主题"
        data-test="theme-picker-menu"
        @click.stop
      >
        <button
          v-for="item in themeOptions"
          :key="item.id"
          type="button"
          class="theme-picker-item"
          :class="{ active: item.id === activeThemeId }"
          role="menuitemradio"
          :aria-checked="item.id === activeThemeId"
          :data-test="`theme-option-${item.id}`"
          @click="selectTheme(item.id)"
        >
          <span class="theme-picker-check" aria-hidden="true">
            <AppIcon v-if="item.id === activeThemeId" name="check" :size="14" :stroke-width="2.25" />
          </span>
          <span class="theme-picker-name">{{ item.name }}</span>
        </button>
      </div>
    </div>
    <button class="icon-btn no-drag" id="btn-toggle-right" title="切换面板" @click="store.toggleRightPanel()">
      <AppIcon name="panel-right" :size="16" :stroke-width="2.25" />
    </button>

    <div v-if="showWindowControls" class="window-controls no-drag">
      <button class="win-btn" title="最小化" data-test="win-min" @click="winMinimize">
        <AppIcon name="minus" :size="15" :stroke-width="2.5" />
      </button>
      <button class="win-btn" :title="maximized ? '还原' : '最大化'" data-test="win-max" @click="toggleMaximize">
        <AppIcon
          :name="maximized ? 'copy' : 'win-max'"
          :size="15"
          :stroke-width="2.25"
          :linecap="maximized ? 'round' : 'butt'"
          :linejoin="maximized ? 'round' : 'miter'"
        />
      </button>
      <button class="win-btn win-close" title="关闭" data-test="win-close" @click="winClose">
        <AppIcon name="x" :size="15" :stroke-width="2.5" />
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import AppIcon from './AppIcon.vue';
import { useAppStore } from '../stores/appStore';
import { isDesktopShell } from '../transport/desktopHost';

const store = useAppStore();
const showWindowControls = computed(() => {
  if (typeof window === 'undefined') return true;
  if ((window as any).__ycTransportActive) {
    return isDesktopShell.value;
  }
  return true;
});

// 自绘标题栏窗口控制：通过 pywebview 桥调用，窗体控制按钮颜色随主题
const maximized = ref(false);
const api = () => (window as any).pywebview?.api;

const FALLBACK_THEMES: Array<{ id: string; name: string }> = [
  { id: 'builtin.dark', name: '内置深色' },
  { id: 'builtin.light', name: '星瑶白' },
  { id: 'builtin.classic', name: '星瑶经典' },
  { id: 'builtin.qq2009', name: '内置 QQ2009' },
];

const themeMenuOpen = ref(false);
const themeMenuWrapRef = ref<HTMLElement | null>(null);

const activeThemeId = computed(() =>
  store.savedGuiTheme?.id || store.guiTheme?.id || (store.themeLight ? 'builtin.light' : 'builtin.dark')
);

const themeOptions = computed(() =>
  store.guiThemes.length > 0 ? store.guiThemes : FALLBACK_THEMES
);

function closeThemeMenu() {
  themeMenuOpen.value = false;
}

function toggleThemeMenu() {
  const next = !themeMenuOpen.value;
  themeMenuOpen.value = next;
  if (next && store.guiThemes.length === 0 && typeof api()?.list_gui_themes === 'function') {
    void store.refreshGuiThemes();
  }
}

function selectTheme(themeId: string) {
  closeThemeMenu();
  if (themeId === activeThemeId.value) return;
  void store.activateGuiTheme(themeId);
}

function onDocumentPointerDown(event: MouseEvent) {
  if (!themeMenuOpen.value) return;
  const wrap = themeMenuWrapRef.value;
  if (wrap && event.target instanceof Node && wrap.contains(event.target)) return;
  closeThemeMenu();
}

function onDocumentKeydown(event: KeyboardEvent) {
  if (themeMenuOpen.value && event.key === 'Escape') {
    closeThemeMenu();
  }
}

async function toggleMaximize() {
  const result = await api()?.window_toggle_maximize?.();
  if (result?.ok) maximized.value = !!result.maximized;
}

// 原生最大化/还原（双击标题栏等效 HTCAPTION 双击）：优先原生 SC_MAXIMIZE/
// SC_RESTORE，bridge 缺省新接口时回退 window_toggle_maximize（JS 桥）。
async function toggleMaximizeNative() {
  cancelPendingDrag();
  const bridge = api();
  if (bridge?.window_native_maximize) {
    const result = await bridge.window_native_maximize();
    if (result?.ok) maximized.value = !!result.maximized;
    return;
  }
  await toggleMaximize();
}

const DBLCLICK_MS = 400;
let dragTimer: ReturnType<typeof setTimeout> | null = null;
let dragArmed = false;
let removePendingDragListeners: (() => void) | null = null;

function cancelPendingDrag() {
  if (dragTimer !== null) {
    clearTimeout(dragTimer);
    dragTimer = null;
  }
  removePendingDragListeners?.();
  removePendingDragListeners = null;
  dragArmed = false;
}

function enterNativeMoveLoop() {
  const shouldStart = dragArmed;
  cancelPendingDrag();
  if (!shouldStart) return;
  void api()?.window_begin_drag?.();
}

const DRAG_THRESHOLD_PX = 4;

function canDrag(event: MouseEvent) {
  const target = event.target;
  return showWindowControls.value && target instanceof Element &&
    (target === event.currentTarget || target.matches('#chat-header, .top-spacer, .crumb, .crumb-name, .crumb-workdir'));
}

async function beginDrag(event: MouseEvent) {
  if (event.detail > 0 && event.detail % 2 === 0) {
    cancelPendingDrag();
    return;
  }
  // 奇数次按下：先设防，延迟进入原生移动循环，等待是否为双击。
  // 若用户在判定窗口内已开始拖动（位移超阈值），立即进移动循环，避免拖拽粘滞。
  cancelPendingDrag();
  dragArmed = true;
  const startX = event.clientX;
  const startY = event.clientY;
  const onMove = (ev: MouseEvent) => {
    if (Math.abs(ev.clientX - startX) > DRAG_THRESHOLD_PX ||
        Math.abs(ev.clientY - startY) > DRAG_THRESHOLD_PX) {
      enterNativeMoveLoop();
    }
  };
  const onMouseUp = () => cancelPendingDrag();
  removePendingDragListeners = () => {
    window.removeEventListener('mousemove', onMove, true);
    window.removeEventListener('mouseup', onMouseUp, true);
  };
  window.addEventListener('mousemove', onMove, true);
  window.addEventListener('mouseup', onMouseUp, true);
  dragTimer = setTimeout(enterNativeMoveLoop, DBLCLICK_MS);
}

async function winMinimize() {
  await api()?.window_minimize?.();
}
function winClose() {
  void api()?.window_close?.();
}

onMounted(async () => {
  document.addEventListener('mousedown', onDocumentPointerDown, true);
  document.addEventListener('keydown', onDocumentKeydown, true);
  try {
    const result = await api()?.window_is_maximized?.();
    if (result?.ok) maximized.value = !!result.maximized;
  } catch {
  }
});
onBeforeUnmount(() => {
  document.removeEventListener('mousedown', onDocumentPointerDown, true);
  document.removeEventListener('keydown', onDocumentKeydown, true);
  cancelPendingDrag();
});

const logoTitle = computed(() =>
  store.version ? `星瑶Code ${store.agentName} v${store.version}` : `星瑶Code ${store.agentName}`
);

const topbarUpdateLabel = computed(() => {
  if (store.updateState.status === 'downloaded') return '立即安装更新';
  if (store.updateState.status === 'downloading') return '下载中';
  return `发现新版本 v${store.updateState.latestVersion}`;
});

const topbarUpdateTitle = computed(() => {
  if (store.updateState.status === 'downloaded') return '安装包已就绪，点击开始安装';
  if (store.updateState.status === 'downloading') return `正在下载：${store.updateState.downloadProgress}%`;
  return `有新版本可用 (v${store.updateState.latestVersion})，点击查看详情`;
});

function handleUpdateClick() {
  if (store.updateState.status === 'downloaded') {
    store.handleInstallClick();
  } else {
    store.openUpdateModal();
  }
}
</script>

<style scoped>
#topbar {
  z-index: 20;
  height: 42px;
  border-bottom: none;
  display: flex;
  align-items: center;
  padding: 0 12px;
  gap: 4px;
  flex-shrink: 0;
  user-select: none;
}

#topbar .icon-btn {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  color: var(--xy-text, var(--text));
}
#topbar .icon-btn:hover,
#topbar .icon-btn.active {
  background: var(--xy-hover, var(--bg2));
  color: var(--xy-text, var(--text));
}
.theme-picker-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
}
.theme-picker-menu {
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  min-width: 152px;
  max-height: min(360px, calc(100vh - 72px));
  overflow-y: auto;
  padding: 6px;
  border-radius: 12px;
  background: var(--float-bg, var(--xy-card, var(--bg1)));
  border: 1px solid var(--xy-border-strong, var(--border));
  box-shadow: var(--xy-shadow-pop, 0 12px 32px rgba(15, 23, 42, 0.14));
  backdrop-filter: blur(14px);
  z-index: 200;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.theme-picker-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  height: 34px;
  padding: 0 12px 0 10px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--xy-text, var(--text));
  font-family: inherit;
  font-size: 13.5px;
  text-align: left;
  cursor: pointer;
  white-space: nowrap;
  transition: background 0.12s ease, color 0.12s ease;
}
.theme-picker-item:hover {
  background: var(--xy-hover, var(--bg2));
}
.theme-picker-item.active {
  font-weight: 500;
}
.theme-picker-check {
  width: 16px;
  height: 16px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  color: var(--xy-text, var(--text));
}
.theme-picker-name {
  overflow: hidden;
  text-overflow: ellipsis;
}
.mobile-sidebar-btn {
  display: none;
}
@media (max-width: 768px) {
  .mobile-sidebar-btn {
    display: inline-flex;
  }
}
#topbar .logo {
  display: flex;
  align-items: center;
  gap: 8px;
  user-select: none;
}
#topbar .sidebar-actions {
  margin-left: auto;
  display: flex;
  gap: 2px;
}
#topbar .sidebar-actions button {
  color: var(--xy-text-2, var(--text-dim));
}
@media (min-width: 769px) {
  #topbar .logo.docked {
    box-sizing: border-box;
    width: var(--sidebar-width);
    height: 100%;
    padding: 0 8px 0 14px;
    margin-left: -12px;
  }
  #topbar .logo .name { white-space: nowrap; }
  #topbar .logo > div:first-of-type { min-width: 0; }
  #topbar [data-test="remote-peer-badge"] { overflow: hidden; text-overflow: ellipsis; }
}
@media (max-width: 768px) {
  #topbar .sidebar-actions { display: none; }
  #topbar:not(:has(.titlebar-drag:empty)) {
    height: auto;
    flex-wrap: wrap;
    row-gap: 0;
  }
  #topbar .logo { height: 42px; margin-right: auto; }
  #topbar .titlebar-drag {
    flex: 0 0 100%;
    height: 38px;
    order: 1;
  }
  #topbar .titlebar-drag:empty { display: none; }
}
#topbar .logo .mark {
  width: 24px;
  height: 24px;
  border-radius: 6px;
  object-fit: cover;
  display: block;
  cursor: pointer;
  transition: transform 0.12s, filter 0.12s;
}
#topbar .logo .mark:hover {
  filter: brightness(1.06);
}
#topbar .logo .mark:active {
  transform: scale(0.95);
}
#topbar .logo .mark:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}
#topbar .logo .name {
  font-size: 14px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--xy-text, var(--text));
}
#topbar .logo .sub {
  color: var(--text-faint);
  font-size: 12px;
}
.top-spacer {
  flex: 1;
}

/* 自绘标题栏拖拽区：占据按钮之间的空隙，双击最大化；pywebview 据此拖动窗口 */
.titlebar-drag {
  flex: 1;
  align-self: stretch;
  min-width: 40px;
}

.window-controls {
  display: flex;
  align-items: center;
  gap: 0;
  margin-left: 4px;
  padding-left: 4px;
  border-left: 1px solid var(--xy-border, var(--border));
}
.win-btn {
  width: 28px;
  height: 28px;
  border: none;
  background: transparent;
  color: var(--xy-text, var(--text));
  line-height: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
  cursor: pointer;
  transition: background 0.12s, color 0.12s;
}
.win-btn:hover {
  background: var(--xy-hover, var(--bg2));
  color: var(--xy-text, var(--text));
}
.win-close:hover {
  background: var(--red);
  color: #fff;
}

.update-topbar-btn {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 11px;
  border-radius: 20px;
  border: 1px solid var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: 0.2s cubic-bezier(0.16, 1, 0.3, 1);
  animation: pulse-border 2.5s infinite;
}
.update-topbar-btn:hover {
  background: var(--accent);
  color: #fff;
  transform: translateY(-1px);
}
.update-topbar-btn.is-downloaded {
  border-color: #238636;
  background: rgba(35, 134, 54, 0.15);
  color: #238636;
  animation: none;
}
.update-topbar-btn.is-downloaded:hover {
  background: #238636;
  color: #fff;
}
.update-topbar-btn.is-downloading {
  border-color: var(--accent);
  animation: none;
}
.progress-tag {
  background: rgba(0, 0, 0, 0.15);
  padding: 1px 5px;
  border-radius: 10px;
  font-size: 10.5px;
  font-family: var(--mono);
}

@keyframes pulse-border {
  0% {
    box-shadow: 0 0 0 0 rgba(var(--accent-rgb, 100, 100, 255), 0.4);
  }
  70% {
    box-shadow: 0 0 0 6px rgba(var(--accent-rgb, 100, 100, 255), 0);
  }
  100% {
    box-shadow: 0 0 0 0 rgba(var(--accent-rgb, 100, 100, 255), 0);
  }
}
</style>
