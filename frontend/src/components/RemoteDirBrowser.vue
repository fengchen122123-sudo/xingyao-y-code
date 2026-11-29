<template>
  <div v-if="store.remoteDirBrowser.show" class="rdb-mask" data-test="remote-dir-browser" @click.self="store.closeRemoteDirBrowser()">
    <div class="rdb-card">
      <div class="rdb-head">
        <span class="rdb-title">{{
          store.remoteDirBrowser.mode === 'files'
            ? '选择远程文件'
            : (store.remoteDirBrowser.plainPick ? '选择工作目录' : '选择项目文件夹')
        }}</span>
        <button class="rdb-close" data-test="rdb-close" @click="store.closeRemoteDirBrowser()">✕</button>
      </div>

      <div class="rdb-pathbar">
        <button
          v-if="!store.remoteDirBrowser.isRoot"
          class="rdb-up"
          data-test="rdb-up"
          @click="goUp"
        >⬆ 上一级</button>
        <span class="rdb-path" data-test="rdb-current">{{ store.remoteDirBrowser.current || '我的电脑' }}</span>
        <span v-if="!store.remoteDirBrowser.isRoot && store.remoteDirBrowser.current" class="rdb-create-actions">
          <button
            class="rdb-up"
            data-test="rdb-new-folder"
            type="button"
            @click="startCreate('folder')"
          >+ 新建文件夹</button>
          <button
            class="rdb-up"
            data-test="rdb-new-file"
            type="button"
            @click="startCreate('file')"
          >+ 新建文件</button>
        </span>
      </div>

      <div v-if="createMode" class="rdb-create-bar" data-test="rdb-create-bar">
        <input
          ref="createInputRef"
          v-model="createName"
          class="rdb-create-input"
          data-test="rdb-create-input"
          type="text"
          :placeholder="createMode === 'folder' ? '输入文件夹名称，回车创建' : '输入文件名称，回车创建'"
          @keydown.enter.prevent="submitCreate"
          @keydown.escape.prevent="cancelCreate"
        />
        <button
          class="rdb-pick"
          data-test="rdb-create-submit"
          type="button"
          :disabled="createBusy || !createName.trim()"
          @click="submitCreate"
        >{{ createBusy ? '创建中…' : '创建' }}</button>
        <button
          class="rdb-pick"
          type="button"
          :disabled="createBusy"
          @click="cancelCreate"
        >取消</button>
      </div>
      <div v-if="createError" class="rdb-create-err" data-test="rdb-create-error">{{ createError }}</div>

      <div class="rdb-list">
        <div v-if="store.remoteDirBrowser.loading" class="rdb-hint">读取中…</div>
        <div v-else-if="store.remoteDirBrowser.error" class="rdb-hint rdb-err">{{ store.remoteDirBrowser.error }}</div>
        <div
          v-else-if="store.remoteDirBrowser.dirs.length === 0 && (store.remoteDirBrowser.mode !== 'files' || store.remoteDirBrowser.files.length === 0)"
          class="rdb-hint"
        >{{ store.remoteDirBrowser.mode === 'files' ? '当前目录为空' : '没有子文件夹了' }}</div>
        <div
          v-for="d in store.remoteDirBrowser.dirs"
          :key="d.path"
          class="rdb-item"
          :class="{ selected: store.remoteDirBrowser.selected === d.path }"
          @click="enterDir(d)"
        >
          <span class="rdb-icon">📁</span>
          <span class="rdb-name">{{ d.name }}</span>
          <button
            v-if="store.remoteDirBrowser.mode !== 'files'"
            class="rdb-pick"
            :data-test="'rdb-select-' + d.name"
            @click.stop="store.remoteDirBrowser.selected = store.remoteDirBrowser.selected === d.path ? '' : d.path"
          >{{ store.remoteDirBrowser.selected === d.path ? '✓ 已选' : '选这个' }}</button>
        </div>
        <template v-if="store.remoteDirBrowser.mode === 'files'">
          <div
            v-for="f in store.remoteDirBrowser.files"
            :key="f.path"
            class="rdb-item"
            :class="{ selected: isFileSelected(f.path) }"
            :data-test="'rdb-file-' + f.name"
            @click="toggleFileSelection(f.path)"
          >
            <span class="rdb-icon">📄</span>
            <span class="rdb-name">{{ f.name }}</span>
            <span v-if="typeof f.size === 'number'" class="rdb-size">{{ formatFileSize(f.size) }}</span>
            <button
              class="rdb-pick"
              :data-test="'rdb-file-select-' + f.name"
              @click.stop="toggleFileSelection(f.path)"
            >{{ isFileSelected(f.path) ? '✓ 已选' : '选择' }}</button>
          </div>
        </template>
      </div>

      <div class="rdb-foot">
        <span class="rdb-selected-path" data-test="rdb-selected">{{
          store.remoteDirBrowser.mode === 'files'
            ? (store.remoteDirBrowser.selectedFiles.length
                ? `已选择 ${store.remoteDirBrowser.selectedFiles.length} 个文件`
                : '请点击列表中的文件进行选择')
            : (store.remoteDirBrowser.selected || '未选择（当前目录可作为工作区）')
        }}</span>
        <button
          v-if="store.remoteDirBrowser.mode === 'files'"
          class="rdb-confirm"
          data-test="rdb-confirm"
          :disabled="store.remoteDirBrowser.loading || store.remoteDirBrowser.selectedFiles.length === 0"
          @click="onConfirm"
        >确认选择 ({{ store.remoteDirBrowser.selectedFiles.length }})</button>
        <button
          v-else
          class="rdb-confirm"
          data-test="rdb-confirm"
          :disabled="store.remoteDirBrowser.loading"
          @click="onConfirm"
        >{{ store.remoteDirBrowser.selected
            ? (store.remoteDirBrowser.plainPick ? '选定该文件夹' : '打开选中的文件夹')
            : '使用当前目录' }}</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, nextTick } from 'vue';
import { useAppStore } from '../stores/appStore';

const store = useAppStore();

const createMode = ref<'' | 'folder' | 'file'>('');
const createName = ref('');
const createBusy = ref(false);
const createError = ref('');
const createInputRef = ref<HTMLInputElement | null>(null);

function enterDir(d: { name: string; path: string }) {
  cancelCreate();
  store.browseRemoteDirs(d.path);
}

function goUp() {
  cancelCreate();
  const cur = store.remoteDirBrowser.current;
  if (!cur) return;
  const norm = cur.replace(/[\\/]+$/, '');
  const idx = Math.max(norm.lastIndexOf('\\'), norm.lastIndexOf('/'));
  if (idx <= 2 && /^[A-Za-z]:/.test(norm)) {
    store.browseRemoteDirs('');
  } else if (idx > 0) {
    store.browseRemoteDirs(norm.slice(0, idx));
  } else {
    store.browseRemoteDirs('');
  }
}

function isFileSelected(path: string): boolean {
  return store.remoteDirBrowser.selectedFiles.includes(path);
}

function toggleFileSelection(path: string) {
  const list = store.remoteDirBrowser.selectedFiles;
  const idx = list.indexOf(path);
  if (idx >= 0) {
    list.splice(idx, 1);
  } else {
    list.push(path);
  }
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

async function startCreate(mode: 'folder' | 'file') {
  createMode.value = mode;
  createName.value = '';
  createError.value = '';
  await nextTick();
  createInputRef.value?.focus();
}

function cancelCreate() {
  createMode.value = '';
  createName.value = '';
  createError.value = '';
}

async function submitCreate() {
  const mode = createMode.value;
  const name = createName.value.trim();
  const parentPath = store.remoteDirBrowser.current;
  if (!mode || !name || !parentPath || createBusy.value) return;
  createBusy.value = true;
  createError.value = '';
  try {
    const res =
      mode === 'folder'
        ? await store.createRemoteFolder(parentPath, name)
        : await store.createRemoteFile(parentPath, name, '');
    if (res?.ok) {
      if (mode === 'file' && store.remoteDirBrowser.mode === 'files' && res.path && !isFileSelected(res.path)) {
        store.remoteDirBrowser.selectedFiles.push(res.path);
      }
      cancelCreate();
    } else {
      createError.value = res?.msg || '创建失败';
    }
  } finally {
    createBusy.value = false;
  }
}

function onConfirm() {
  if (store.remoteDirBrowser.mode === 'files') {
    store.confirmRemoteFiles();
    return;
  }
  // 勾选了子目录就打开它；否则把当前浏览的目录作为工作区
  store.confirmRemoteWorkspace(!store.remoteDirBrowser.selected);
}
</script>

<style scoped>
.rdb-mask {
  position: fixed; inset: 0; z-index: 5400;
  background: var(--xy-modal-mask, rgba(0, 0, 0, 0.36));
  backdrop-filter: blur(4px);
  -webkit-backdrop-filter: blur(4px);
  display: flex; align-items: center; justify-content: center;
  padding: 16px;
}
.rdb-card {
  width: min(560px, 94vw); max-height: 80vh;
  background: var(--xy-card, var(--bg1, #fff)); color: var(--xy-text, var(--text, #222));
  border: 1px solid var(--xy-border-strong, var(--border, #eee));
  border-radius: 16px; display: flex; flex-direction: column;
  box-shadow: var(--xy-shadow-pop, 0 12px 40px rgba(0, 0, 0, 0.25));
  overflow: hidden;
}
.rdb-head {
  display: flex; align-items: center; justify-content: space-between;
  padding: 14px 18px; border-bottom: 1px solid var(--xy-border, #eee);
}
.rdb-title { font-weight: 600; font-size: 15px; }
.rdb-close {
  border: none; background: transparent; font-size: 15px;
  cursor: pointer; color: var(--xy-text-3, #999); padding: 4px 8px; border-radius: 6px;
}
.rdb-close:hover { background: var(--xy-hover, rgba(0, 0, 0, 0.05)); color: var(--xy-text, #222); }
.rdb-pathbar {
  display: flex; align-items: center; gap: 8px;
  padding: 8px 18px; border-bottom: 1px solid var(--xy-border, #eee);
}
.rdb-up {
  border: 1px solid var(--xy-border-strong, #ddd); background: transparent;
  border-radius: 8px; padding: 4px 10px; font-size: 12px; cursor: pointer;
  color: var(--xy-text, #222); white-space: nowrap;
}
.rdb-up:hover { background: var(--xy-hover, rgba(0, 0, 0, 0.05)); }
.rdb-path {
  font-size: 12px; color: var(--xy-text-3, #888);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  direction: rtl; text-align: left;
}
.rdb-list { flex: 1; overflow-y: auto; padding: 6px 10px; min-height: 200px; }
.rdb-hint { padding: 24px 0; text-align: center; color: var(--xy-text-3, #999); font-size: 13px; }
.rdb-err { color: var(--xy-rose, #d33); }
.rdb-item {
  display: flex; align-items: center; gap: 8px;
  padding: 9px 10px; border-radius: 8px; font-size: 13.5px;
  cursor: pointer;
}
.rdb-item:hover { background: var(--xy-hover, rgba(0, 0, 0, 0.04)); }
.rdb-item:active { background: var(--xy-hover, rgba(0, 0, 0, 0.05)); }
.rdb-item.selected { background: var(--xy-accent-soft, rgba(64, 128, 255, 0.12)); }
.rdb-icon { flex: none; }
.rdb-name { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rdb-pick {
  flex: none; border: 1px solid var(--xy-border-strong, #ddd);
  background: transparent; border-radius: 999px;
  padding: 3px 10px; font-size: 12px; cursor: pointer;
  color: var(--xy-text, #222);
}
.rdb-foot {
  display: flex; align-items: center; gap: 10px;
  padding: 12px 18px; border-top: 1px solid var(--xy-border, #eee);
}
.rdb-selected-path {
  flex: 1; font-size: 11.5px; color: var(--xy-text-3, #888);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.rdb-confirm {
  flex: none; border: none; border-radius: 9px;
  background: var(--xy-accent, var(--accent, #3b82f6)); color: var(--xy-accent-fg, #fff);
  padding: 8px 16px; font-size: 13px; font-weight: 500; cursor: pointer;
}
.rdb-confirm:disabled { opacity: 0.5; }
.rdb-create-actions {
  display: flex; align-items: center; gap: 4px; margin-left: auto; flex: none;
}
.rdb-create-bar {
  display: flex; align-items: center; gap: 6px;
  padding: 8px 18px; border-bottom: 1px solid var(--xy-border, #eee);
  background: var(--xy-bg2, rgba(0, 0, 0, 0.02));
}
.rdb-create-input {
  flex: 1; min-width: 0; font-size: 12.5px; padding: 5px 9px;
  border: 1px solid var(--xy-border-strong, #ddd); border-radius: 7px;
  background: var(--xy-card, var(--bg1, #fff)); color: var(--xy-text, var(--text, #222));
}
.rdb-create-err {
  padding: 6px 18px; font-size: 12px; color: var(--xy-rose, #d33);
}
.rdb-size {
  flex: none; font-size: 11px; color: var(--xy-text-3, #888);
}
</style>
