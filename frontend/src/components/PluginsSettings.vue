<template>
  <div class="plugins-settings" :class="{ 'settings-page--mobile': isMobile }">
    <header class="settings-header">
      <div>
        <h1>插件</h1>
        <p>插件随安装/删除自动出现或消失；提供设置页的插件可在这里配置。</p>
      </div>
      <button class="icon-button" title="刷新插件列表" data-test="plugins-refresh" @click="store.refreshPlugins()">
        <AppIcon name="refresh" :size="14" />
      </button>
    </header>

    <section class="model-settings-card">
      <aside class="provider-list">
        <div class="list-label">已安装插件</div>
        <button
          v-for="p in store.plugins"
          :key="p.name"
          class="provider-item"
          :class="{ active: selectedName === p.name }"
          :data-test="`plugin-item-${p.name}`"
          @click="selectPlugin(p.name)"
        >
          <span class="provider-logo"><AppIcon name="layers" :size="13" /></span>
          <span class="provider-name">{{ p.name }}</span>
          <span class="plugin-badge" :class="'tone-' + badgeTone(p)">{{ badgeText(p) }}</span>
        </button>
        <div v-if="!store.plugins.length" class="provider-empty">
          暂无插件：把插件目录放入 ~/.xingyaocode/plugins/ 后点右上角刷新
        </div>
      </aside>

      <PluginSettingsPanel v-if="selectedName" :name="selectedName" />
        <div v-if="!selectedName" class="provider-detail">
          <div class="provider-empty">选择左侧的插件查看它的设置页</div>
        </div>
    </section>

    <section class="downloadable-plugins" data-test="downloadable-plugins">
      <div class="downloadable-head">
        <div>
          <h2>可下载插件</h2>
          <p>不随安装包提供，点「下载」后按需安装到 ~/.xingyaocode/plugins/。</p>
        </div>
        <button class="icon-button" type="button" title="刷新可下载插件" data-test="downloadable-refresh" @click="loadDownloadables()">
          <AppIcon name="refresh" :size="14" />
        </button>
      </div>
      <div v-if="downloadables.length" class="downloadable-list">
        <div
          v-for="item in downloadables"
          :key="item.name"
          class="downloadable-card"
          :data-test="`downloadable-${item.name}`"
        >
          <div class="downloadable-copy">
            <div class="downloadable-title-line">
              <strong class="downloadable-title">{{ item.display_name }}</strong>
              <span class="downloadable-name">{{ item.name }}</span>
              <span v-if="merged(item).installed" class="downloadable-badge ok">已安装</span>
              <span v-else class="downloadable-badge">未安装</span>
            </div>
            <p class="downloadable-desc">{{ item.description }}</p>
            <div v-if="isDownloading(item)" class="downloadable-progress" data-test="downloadable-progress">
              <span class="downloadable-progress-bar"><i :style="{ width: progressPercent(item) + '%' }"></i></span>
              <span class="downloadable-progress-text">{{ stageText(item) }} {{ progressPercent(item) }}%</span>
            </div>
            <p v-else-if="merged(item).error" class="downloadable-error" data-test="downloadable-error">{{ merged(item).error }}</p>
          </div>
          <div class="downloadable-actions">
            <template v-if="isDownloading(item)">
              <button class="secondary-button compact-sm" type="button" data-test="downloadable-cancel" @click="cancelPluginDownload(item.name)">取消</button>
            </template>
            <template v-else-if="merged(item).installed">
              <button class="secondary-button compact-sm danger-soft" type="button" data-test="downloadable-uninstall" @click="uninstallPlugin(item.name)">卸载</button>
            </template>
            <template v-else>
              <button class="primary-button compact-sm" type="button" data-test="downloadable-install" @click="downloadPlugin(item.name)">下载</button>
            </template>
          </div>
        </div>
      </div>
      <div v-else class="provider-empty">暂无可下载插件</div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from 'vue';
import AppIcon from './AppIcon.vue';
import PluginSettingsPanel from './PluginSettingsPanel.vue';
import { useIsMobile } from '../composables/useViewport';
import { useAppStore } from '../stores/appStore';

const store = useAppStore();

const selectedName = ref('');
const isMobile = useIsMobile();
const downloadables = ref<Array<Record<string, any>>>([]);

function api(): any {
  return (window as any).pywebview?.api;
}

async function loadDownloadables() {
  const bridge = api();
  if (!bridge?.get_downloadable_plugins) return;
  try {
    const res = await bridge.get_downloadable_plugins();
    if (res?.ok && Array.isArray(res.plugins)) {
      downloadables.value = res.plugins;
    }
  } catch {
    // 旁路读取失败不影响已安装插件区
  }
}

/** 合并后端状态与事件推送的实时进度 */
function merged(item: Record<string, any>): Record<string, any> {
  const live = store.pluginDownloads?.[String(item.name || '')];
  return live ? { ...item, ...live } : item;
}

function isDownloading(item: Record<string, any>): boolean {
  const live = store.pluginDownloads?.[String(item.name || '')];
  const stage = String(live?.stage || '');
  return stage === 'downloading' || stage === 'extracting' || Boolean(live?.downloading);
}

function progressPercent(item: Record<string, any>): number {
  const live = store.pluginDownloads?.[String(item.name || '')];
  const value = Number(live?.percent ?? 0);
  return Number.isFinite(value) ? Math.max(0, Math.min(100, Math.round(value))) : 0;
}

function stageText(item: Record<string, any>): string {
  const live = store.pluginDownloads?.[String(item.name || '')];
  return String(live?.stage || '') === 'extracting' ? '安装中' : '下载中';
}

async function downloadPlugin(name: string) {
  const bridge = api();
  if (!bridge?.download_plugin) return;
  try {
    await bridge.download_plugin(name);
    await loadDownloadables();
  } catch {
    // 失败原因由事件推送
  }
}

async function cancelPluginDownload(name: string) {
  const bridge = api();
  if (!bridge?.cancel_plugin_download) return;
  try {
    await bridge.cancel_plugin_download(name);
  } catch {
    // 忽略取消失败
  }
}

async function uninstallPlugin(name: string) {
  if (!window.confirm('卸载这个插件？卸载后对应工具不可用，可随时重新下载。')) return;
  const bridge = api();
  if (!bridge?.uninstall_downloaded_plugin) return;
  try {
    await bridge.uninstall_downloaded_plugin(name);
    await Promise.all([loadDownloadables(), store.refreshPlugins()]);
  } catch {
    // 忽略卸载失败
  }
}

watch(
  () => Object.values(store.pluginDownloads || {}).map((x: any) => `${x.name}:${x.stage}`).join(','),
  () => {
    const stages = Object.values(store.pluginDownloads || {}).map((x: any) => String(x?.stage || ''));
    if (stages.some((s) => s === 'done' || s === 'error' || s === 'cancelled')) {
      void loadDownloadables();
    }
  },
);

onMounted(() => {
  void loadDownloadables();
});

function badgeText(p: any): string {
  if (p.status === 'untrusted') return '未信任';
  if (p.status === 'disabled') return '未启用';
  if (p.status === 'failed') return '加载失败';
  return '使用中';
}
function badgeTone(p: any): string {
  if (p.status === 'failed') return 'err';
  if (p.status === 'untrusted') return 'warn';
  if (p.status === 'disabled') return 'muted';
  return 'ok';
}

function selectPlugin(name: string) {
  selectedName.value = name;
}

watch(
  () => (store.plugins || []).map((p: any) => p.name).join(','),
  (names) => {
    if (selectedName.value && !String(names).split(',').includes(selectedName.value)) {
      selectedName.value = '';
    }
  }
);
</script>

<style scoped>
.plugins-settings { max-width: 1120px; margin: 0 auto; }

.settings-header { display: flex; align-items: center; justify-content: space-between; margin: 0 auto 20px; }
.settings-header h1 { margin: 0 0 6px; font-size: 22px; font-weight: 600; letter-spacing: -0.02em; }
.settings-header p { margin: 0; color: var(--xy-text-3, var(--text-faint)); font-size: 12.5px; }
.icon-button { width: 30px; height: 30px; display: inline-flex; align-items: center; justify-content: center; border-radius: 8px; background: transparent; color: var(--xy-text-2, var(--text-dim)); border: 1px solid var(--xy-border, var(--border)); }
.icon-button:hover { background: var(--xy-hover, var(--bg2)); color: var(--xy-text, var(--text)); }
.model-settings-card { display: grid; grid-template-columns: 260px minmax(0, 1fr); min-height: 580px; border: 1px solid var(--xy-border, var(--border)); border-radius: 14px; background: var(--xy-card, var(--bg1)); overflow: hidden; }
.provider-list { padding: 14px 10px; border-right: 1px solid var(--xy-border, var(--border)); background: var(--xy-surface, var(--bg2)); overflow-y: auto; }
.provider-detail { padding: 28px 32px; }
.list-label { padding: 4px 10px 8px; color: var(--xy-text-3, var(--text-faint)); font-size: 11px; font-weight: 600; }
.provider-empty { padding: 12px 10px; color: var(--xy-text-3, var(--text-faint)); font-size: 12px; }
.provider-item { width: 100%; display: flex; align-items: center; gap: 9px; padding: 7px 10px; border: 1px solid transparent; border-radius: 8px; background: transparent; color: var(--xy-text-2, var(--text-dim)); text-align: left; cursor: pointer; transition: background .15s ease, color .15s ease, border-color .15s ease; }
.provider-item:hover { background: var(--xy-hover, var(--bg3)); color: var(--xy-text, var(--text)); }
.provider-item.active { background: var(--xy-card, var(--bg1)); border-color: var(--xy-border, var(--border)); color: var(--xy-text, var(--text)); font-weight: 500; box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04); }
.provider-logo { width: 24px; height: 24px; display: grid; place-items: center; border-radius: 7px; background: var(--accent-soft); color: var(--accent); flex-shrink: 0; }
.provider-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13px; }

.plugin-badge { flex-shrink: 0; padding: 1px 8px; border: 1px solid var(--border); border-radius: 999px; background: var(--bg3); color: var(--text-faint); font-size: 10.5px; white-space: nowrap; }
.plugin-badge.tone-ok { color: var(--green); border-color: color-mix(in srgb, var(--green) 35%, var(--border)); }
.plugin-badge.tone-warn { color: var(--yellow); border-color: color-mix(in srgb, var(--yellow) 35%, var(--border)); }
.plugin-badge.tone-err { color: var(--red); border-color: color-mix(in srgb, var(--red) 35%, var(--border)); }
.plugin-badge.tone-muted { color: var(--text-faint); }

.downloadable-plugins { margin-top: 20px; border: 1px solid var(--xy-border, var(--border)); border-radius: 14px; background: var(--xy-card, var(--bg1)); padding: 16px 18px; }
.downloadable-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 10px; }
.downloadable-head h2 { margin: 0 0 4px; font-size: 15px; font-weight: 600; }
.downloadable-head p { margin: 0; color: var(--xy-text-3, var(--text-faint)); font-size: 12px; }
.downloadable-list { display: flex; flex-direction: column; gap: 10px; }
.downloadable-card { display: flex; align-items: flex-start; justify-content: space-between; gap: 14px; padding: 12px 14px; border: 1px solid var(--xy-border, var(--border)); border-radius: 10px; background: var(--xy-surface, var(--bg2)); }
.downloadable-copy { flex: 1; min-width: 0; }
.downloadable-title-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 4px; }
.downloadable-title { font-size: 13.5px; }
.downloadable-name { font-size: 11px; color: var(--text-faint); font-family: var(--mono); }
.downloadable-badge { padding: 1px 8px; border: 1px solid var(--border); border-radius: 999px; font-size: 10.5px; color: var(--text-faint); }
.downloadable-badge.ok { color: var(--green); border-color: color-mix(in srgb, var(--green) 35%, var(--border)); }
.downloadable-desc { margin: 0; color: var(--xy-text-2, var(--text-dim)); font-size: 12px; line-height: 1.55; }
.downloadable-progress { display: flex; align-items: center; gap: 8px; margin-top: 8px; }
.downloadable-progress-bar { flex: 1; height: 6px; border-radius: 999px; background: var(--bg3); overflow: hidden; }
.downloadable-progress-bar i { display: block; height: 100%; background: var(--accent); border-radius: 999px; transition: width .15s ease; }
.downloadable-progress-text { font-size: 11.5px; color: var(--text-faint); white-space: nowrap; }
.downloadable-error { margin: 6px 0 0; font-size: 12px; color: var(--red); }
.downloadable-actions { display: flex; gap: 6px; flex: none; }

.plugins-settings.settings-page--mobile .settings-header { align-items: flex-start; }
.plugins-settings.settings-page--mobile .settings-header h1 { font-size: 24px; letter-spacing: -0.5px; }
.plugins-settings.settings-page--mobile .model-settings-card { grid-template-columns: 1fr; min-height: 0; }
.plugins-settings.settings-page--mobile .provider-list { border-right: 0; border-bottom: 1px solid var(--border); padding: 12px; }
.plugins-settings.settings-page--mobile .provider-detail { padding: 18px 16px 22px; }
</style>
