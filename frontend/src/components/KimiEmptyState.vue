<template>
  <div class="kimi-empty-container">
    <div class="kimi-hero">
      <div class="kimi-title-row">
        <span class="kimi-title" data-test="empty-greeting-title" :title="heroTitle">{{ welcomeTitle }}</span>
      </div>
      <div v-if="companionLine" class="companion-line" data-test="empty-companion-line">{{ companionLine }}</div>
    </div>

    <!-- 空白新会话页上的提示（如拖放失败）：留在本页展示，不写消息流，
         避免页面被一条 notice 顶成对话视图 -->
    <div
      v-if="store.emptyStateNotice"
      class="kimi-empty-notice"
      :class="{ 'is-error': store.emptyStateNotice.kind === 'error' }"
      data-test="empty-state-notice"
      role="status"
    >
      <span class="kimi-empty-notice-icon">
        <AppIcon
          :name="store.emptyStateNotice.kind === 'error' ? 'triangle-alert' : 'info'"
          :size="15"
        />
      </span>
      <div class="kimi-empty-notice-body">
        <span class="kimi-empty-notice-title">提示</span>
        <span class="kimi-empty-notice-text">{{ store.emptyStateNotice.message }}</span>
      </div>
      <button
        type="button"
        class="kimi-empty-notice-close"
        data-test="empty-state-notice-close"
        title="关闭提示"
        aria-label="关闭提示"
        @click="store.dismissEmptyStateNotice()"
      ><AppIcon name="x" :size="13" :stroke-width="2" /></button>
    </div>

    <div class="kimi-card" ref="kimiCardRef" :class="{ 'drop-hover': dragging }">
      <AttachmentChips :items="attachments" @remove="removeAttachment" @open="openAttachmentImage" />
      <InputSuggest
        :items="suggestItems"
        :active-index="suggestIndex"
        :empty-hint="suggestEmpty"
        @select="applySuggest"
        @hover="i => suggestIndex = i"
      />
      <div class="kimi-field">
        <ComposerEditor
          ref="editorRef"
          v-model="inputVal"
          :min-height="75"
          :skill-ids="skillIds"
          :command-ids="commandIds"
          :placeholder="`给${store.agentName}发消息，输入 / 调用技能，@ 引用文件`"
          @keydown="handleKeydown"
          @input="detectToken"
          @click="detectToken"
          @keyup="detectToken"
          @paste="handlePaste"
        />
      </div>

      <div class="kimi-card-bar">
        <div ref="barLeftRef" class="kimi-bar-left">
          <button
            ref="attachBtnRef"
            data-test="attachment-button"
            class="kimi-pill-btn kimi-icon-btn"
            title="添加附件"
            @click.stop="onAttachClick"
          ><AppIcon name="plus" :size="17" :stroke-width="1.8" /></button>
          <button
            data-test="screen-snip-button"
            class="kimi-pill-btn kimi-icon-btn snip-pill"
            title="截图：框选屏幕任意区域"
            @click.stop="onScreenSnipClick"
          ><AppIcon name="scissors" :size="14.5" :stroke-width="1.8" /></button>
          <input ref="touchFileInputRef" type="file" multiple style="display:none" @change="onPickInputChange">
          <button v-if="!isSecretarySession" ref="workdirBtnRef" type="button"
            class="kimi-footer-workdir" :title="isGlobalWorkdir ? '选择项目' : store.workdir"
            :aria-expanded="showWorkdirDropdown" @click.stop="toggleWorkdirDropdown">
            <AppIcon name="folder" :size="15" />
            <span class="workdir-label">{{ isGlobalWorkdir ? '选择项目' : store.currentWorkdirLabel }}</span>
            <AppIcon name="chevron-down" :size="11" />
          </button>
          <span class="composer-sep" aria-hidden="true"></span>
          <button
            ref="permBtnRef"
            data-test="permission-button"
            class="kimi-pill-btn permission-mode-btn"
            :class="`perm-${store.permissionMode}`"
            title="切换权限模式"
            @click.stop="togglePermDropdown"
          ><AppIcon class="perm-icon" name="shield" :size="13" :stroke-width="2" /><span class="perm-label">{{ formatPermMode(store.permissionMode) }}</span><AppIcon class="permission-chevron" name="chevron-down" :size="11" /></button>
        </div>

        <div ref="barRightRef" class="kimi-bar-right">
          <button
            ref="modelBtnRef"
            data-test="model-button"
            class="kimi-pill-btn model-chip"
            title="切换模型"
            @click.stop="toggleModelCascader"
          ><AppIcon class="model-icon" name="box" :size="13" :stroke-width="2" /><span class="model-label">{{ store.activeModelName || '选择模型' }}</span><span class="model-chevron" aria-hidden="true">▾</span></button>

          <ReasoningSelector
            ref="reasoningSelectorRef"
            variant="hero"
            @open="closeComposerMenus"
          />

          <button
            data-test="send-button"
            class="kimi-send-btn"
            :class="{ active: (inputVal.trim() || attachments.length) && !store.currentSessionRunning }"
            :disabled="store.currentSessionRunning"
            title="发送消息 (Enter)"
            @click="handleSend"
          ><AppIcon name="arrow-up" :size="14" :stroke-width="2.2" /></button>
        </div>
      </div>
    </div>

    <div
      v-if="isSecretarySession"
      class="kimi-project-prompts"
      data-test="secretary-prompt-suggestions"
    >
      <button
        v-for="item in secretaryPromptSuggestions"
        :key="item.id"
        type="button"
        class="kimi-prompt-chip"
        data-test="secretary-prompt-chip"
        :title="item.prompt"
        @click="applyProjectPrompt(item)"
      >{{ item.label }}</button>
    </div>

    <div
      v-if="!isSecretarySession && projectPromptSuggestions.length"
      class="kimi-project-prompts"
      data-test="project-prompt-suggestions"
    >
      <button
        v-for="(item, index) in projectPromptSuggestions"
        :key="item.id"
        type="button"
        class="kimi-prompt-chip"
        :class="{ 'is-ai': store.workspacePromptSource === 'ai' }"
        data-test="project-prompt-chip"
        :title="item.prompt"
        @click="applyProjectPrompt(item)"
      ><AppIcon
          :name="['file-code', 'search', 'file-text'][index % 3]!"
          :size="14"
        /><span class="kimi-prompt-chip-text">{{ item.label }}</span></button>
      <button
        type="button"
        class="kimi-prompt-refresh-btn"
        data-test="project-prompt-refresh"
        :disabled="store.workspacePromptRefreshing"
        :title="store.workspacePromptRefreshing ? '正在结合工作区生成智能提示…' : '换一批智能提示'"
        @click="refreshProjectPrompts"
      ><AppIcon
          name="refresh"
          :size="12.5"
          :stroke-width="1.9"
          :class="{ 'icon-spin': store.workspacePromptRefreshing }"
        /></button>
    </div>

    <div v-if="showWorkdirDropdown" class="workdir-dropdown" :style="workdirDropdownStyle" @click.stop>
      <div
        v-if="!isGlobalWorkdir"
        class="workdir-item"
        @click="chooseGlobal"
      >
        <span class="wd-label"><AppIcon name="message-square" :size="13" /> 普通对话</span>
      </div>
      <div
        v-for="g in projectGroups"
        :key="g.folder_path"
        class="workdir-item"
        :class="{ active: g.folder_path === store.workdir }"
        @click="chooseProject(g.folder_path)"
      >
        <span class="wd-label"><AppIcon name="folder" :size="13" /> {{ g.folder_name }}</span>
        <span v-if="g.folder_path === store.workdir" class="wd-check"><AppIcon name="check" :size="13" :stroke-width="2" /></span>
      </div>
      <div class="workdir-sep"></div>
      <div class="workdir-item" @click="chooseOpenFolder">
        <span class="wd-label"><AppIcon name="plus" :size="13" /> 进入项目工作区…</span>
      </div>
    </div>

    <ModelCascader 
      :visible="showModelCascader" 
      :anchor-el="modelBtnRef" 
      @close="showModelCascader = false" 
    />
    <PermDropdown 
      :visible="showPermDropdown" 
      :anchor-el="permBtnRef" 
      @close="showPermDropdown = false" 
    />

  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue';
import { useAppStore } from '../stores/appStore';
import { useGitStore } from '../stores/gitStore';
import type { WorkspacePromptSuggestion } from '../types/pywebview';
import { formatPermMode } from '../utils/markdown';
import {
  formatEmptyStateGreeting,
  getTimeGreetingSlot,
  pickNextGreetingVariantIndex,
} from '../utils/emptyStateGreeting';
import AppIcon from './AppIcon.vue';
import ModelCascader from './ModelCascader.vue';
import PermDropdown from './PermDropdown.vue';
import ReasoningSelector from './ReasoningSelector.vue';
import AttachmentChips from './AttachmentChips.vue';
import InputSuggest from './InputSuggest.vue';
import ComposerEditor from './ComposerEditor.vue';
import { useAttachments } from '../composables/useAttachments';
import { useIsTouch } from '../composables/useIsTouch';
import { useSuggest } from '../composables/useSuggest';

const store = useAppStore();
const gitStore = useGitStore();
const greetingSlot = ref(getTimeGreetingSlot());
const greetingVariantIndex = ref(pickNextGreetingVariantIndex(greetingSlot.value));
const companionLine = ref('');
const heroTitle = computed(() =>
  formatEmptyStateGreeting(greetingSlot.value, store.agentName, greetingVariantIndex.value),
);
let greetingTimer: number | null = null;

async function loadCompanionLine() {
  try {
    const api = (window as any).pywebview?.api;
    if (!api?.companion_brief) return;
    const res = await api.companion_brief();
    companionLine.value = res?.ok && typeof res.line === 'string' ? res.line : '';
  } catch {
    companionLine.value = '';
  }
}

function rollGreeting(forceNext = false) {
  const nextSlot = getTimeGreetingSlot();
  if (forceNext || nextSlot !== greetingSlot.value) {
    greetingSlot.value = nextSlot;
    greetingVariantIndex.value = pickNextGreetingVariantIndex(nextSlot);
  }
}

onMounted(() => {
  greetingTimer = window.setInterval(() => rollGreeting(false), 60_000);
  void loadCompanionLine();
});
onUnmounted(() => {
  if (greetingTimer !== null) {
    window.clearInterval(greetingTimer);
    greetingTimer = null;
  }
});
const inputVal = computed<string>({
  get: () => store._getSessionRuntime().composerText || '',
  set: value => { store._getSessionRuntime().composerText = value; },
});
const editorRef = ref<InstanceType<typeof ComposerEditor> | null>(null);
const composerControl = computed(() => editorRef.value?.control ?? null);

const showModelCascader = ref(false);
const showPermDropdown = ref(false);
const showWorkdirDropdown = ref(false);
const workdirDropdownStyle = ref<Record<string, string>>({});

const modelBtnRef = ref<HTMLElement | null>(null);
const permBtnRef = ref<HTMLElement | null>(null);
const workdirBtnRef = ref<HTMLElement | null>(null);
const reasoningSelectorRef = ref<{ close: () => void } | null>(null);

const projectGroups = computed(() =>
  store.sessionGroups.filter(g => !g.is_global && !g.is_secretary && g.folder_path && g.folder_path !== 'GLOBAL')
);
const isGlobalWorkdir = computed(() =>
  !store.workdir || store.currentWorkdirLabel === '对话' || store.currentWorkdirLabel === 'GLOBAL'
);

const isSecretarySession = computed(() =>
  Boolean((store as { currentSessionIsSecretary?: boolean }).currentSessionIsSecretary),
);

watch(
  [() => store.currentSessionName, () => store.workdir, () => isSecretarySession.value],
  () => {
    rollGreeting(true);
    void loadCompanionLine();
  },
);
watch(
  () => store.settingsOpen,
  (open) => { if (!open) void loadCompanionLine(); },
);
const secretaryPromptSuggestions = [
  {
    id: 'sec-analyze-history',
    label: '分析近期历史会话与进展',
    prompt: '帮我盘点所有项目最近的活跃历史会话，汇总已完成事项、遗留问题和下一步建议。',
  },
  {
    id: 'sec-list-dispatches',
    label: '查看近期派发任务状态',
    prompt: '查询最近派出去的任务（list_dispatches）现在的状态、完成结论或需要我拍板的事项。',
  },
  {
    id: 'sec-manage-memory',
    label: '查看或更新个人偏好记忆',
    prompt: '查看你当前记下的跨项目个人偏好记忆，看看有哪些信息需要补充或更新。',
  },
];
const welcomeTitle = computed(() => {
  if (isSecretarySession.value) return heroTitle.value;
  return isGlobalWorkdir.value ? '今天想做点什么？' : `想在 ${store.currentWorkdirLabel} 里做什么？`;
});

const globalShortcuts = [
  { id: 'code', label: '写代码', prompt: '帮我编写代码，实现以下需求：' },
  { id: 'debug', label: '排查报错', prompt: '帮我分析以下报错，定位原因并给出修复建议：' },
  { id: 'docs', label: '整理文档', prompt: '帮我整理以下内容，提炼要点并编写文档：' },
];
const projectShortcuts = [
  { id: 'overview', label: '了解项目', prompt: '介绍这个项目的目录结构、核心模块和启动方式。' },
  { id: 'review', label: '审查改动', prompt: '请审查工作区的改动，优先检查潜在错误和缺失的测试。' },
  { id: 'test', label: '运行测试', prompt: '请运行项目相关测试并汇总结果。' },
];
const projectPromptSuggestions = computed(() => {
  if (store.workspacePromptSuggestions.length) return store.workspacePromptSuggestions;
  return isGlobalWorkdir.value ? globalShortcuts : projectShortcuts;
});

function normalizeDirKey(path: string): string {
  return String(path || '').replace(/\//g, '\\').replace(/\\+$/, '').toLowerCase();
}

function getMatchingGitSnapshot() {
  if (isGlobalWorkdir.value || !store.workdir) return null;
  return gitStore.snapshot && normalizeDirKey(gitStore.workdir) === normalizeDirKey(store.workdir)
    ? gitStore.snapshot
    : null;
}

function refreshProjectPrompts() {
  if (isSecretarySession.value) return;
  const target = isGlobalWorkdir.value || !store.workdir ? 'GLOBAL' : store.workdir;
  void store.loadWorkspacePromptSuggestions(target, getMatchingGitSnapshot(), {
    forceRefresh: true,
  });
}

watch(
  [
    () => store.workdir,
    () => isGlobalWorkdir.value,
    () => gitStore.workdir,
    () => gitStore.snapshot?.branch_name,
    () => gitStore.snapshot?.head_oid ?? '',
    () => gitStore.snapshot?.worktree_version ?? '',
    () => gitStore.snapshot?.staged.length ?? 0,
    () => gitStore.snapshot?.unstaged.length ?? 0,
    () => gitStore.snapshot?.untracked.length ?? 0,
    () => gitStore.snapshot?.conflicts.length ?? 0,
    () => gitStore.snapshot?.ahead ?? 0,
  ],
  () => {
    if (isGlobalWorkdir.value || !store.workdir) {
      void store.loadWorkspacePromptSuggestions('GLOBAL');
      return;
    }
    void store.loadWorkspacePromptSuggestions(store.workdir, getMatchingGitSnapshot());
  },
  { immediate: true },
);

function applyProjectPrompt(item: WorkspacePromptSuggestion) {
  inputVal.value = item.prompt;
  void nextTick(() => {
    const ctrl = composerControl.value;
    if (ctrl) {
      ctrl.focus();
      ctrl.setSelectionRange(item.prompt.length, item.prompt.length);
    }
  });
}

function toggleWorkdirDropdown() {
  reasoningSelectorRef.value?.close();
  showWorkdirDropdown.value = !showWorkdirDropdown.value;
  if (showWorkdirDropdown.value && workdirBtnRef.value) {
    const r = workdirBtnRef.value.getBoundingClientRect();
    workdirDropdownStyle.value = {
      position: 'fixed',
      bottom: `${window.innerHeight - r.top + 6}px`,
      left: `${Math.max(8, Math.min(r.left, window.innerWidth - 248))}px`,
      maxHeight: `${r.top - 14}px`,
    };
  }
}

function chooseGlobal() {
  showWorkdirDropdown.value = false;
  void store.createGlobalSession();
}

function chooseProject(folderPath: string) {
  showWorkdirDropdown.value = false;
  if (folderPath !== store.workdir) {
    void store.createSessionInGroup(folderPath);
  }
}

function chooseOpenFolder() {
  showWorkdirDropdown.value = false;
  store.openWorkspaceFolder();
}

function onGlobalClickForWorkdir(e: MouseEvent) {
  if (showWorkdirDropdown.value && workdirBtnRef.value && !workdirBtnRef.value.contains(e.target as Node)) {
    showWorkdirDropdown.value = false;
  }
}
onMounted(() => document.addEventListener('click', onGlobalClickForWorkdir));
onUnmounted(() => document.removeEventListener('click', onGlobalClickForWorkdir));

function toggleModelCascader() {
  reasoningSelectorRef.value?.close();
  showPermDropdown.value = false;
  showModelCascader.value = !showModelCascader.value;
}

function togglePermDropdown() {
  reasoningSelectorRef.value?.close();
  showModelCascader.value = false;
  showPermDropdown.value = !showPermDropdown.value;
}

function closeComposerMenus() {
  showModelCascader.value = false;
  showPermDropdown.value = false;
  showWorkdirDropdown.value = false;
}

const { attachments, pickAttachments, removeAttachment, clearAttachments, handlePaste, dragging, bindDrop, uploadFiles, openAttachmentImage } = useAttachments();
const { suggestItems, suggestIndex, suggestEmpty, skillIds, commandIds, detectToken, applySuggest, onKeydown, clearSuggest } = useSuggest(inputVal, composerControl);

// 输入卡片容器：拖拽文件进入时高亮提示，drop 由原生事件桥（pywebview）提供完整路径
const kimiCardRef = ref<HTMLElement | null>(null);
onMounted(() => { if (kimiCardRef.value) bindDrop(kimiCardRef.value); });

// 权限胶囊要不要收成纯图标，改由实测溢出决定：`.kimi-bar-left` 允许收缩到 0 宽
// 并裁掉溢出内容，于是「完整形态需要多宽 / 实际可用多宽」一次量得准。
// 固定容器阈值只能按最宽的模型名估算，正常宽度下也会先把权限文字收掉。
const barLeftRef = ref<HTMLElement | null>(null);
const barRightRef = ref<HTMLElement | null>(null);
let barMeasureFrame = 0;
let barObserver: ResizeObserver | null = null;

function measureBarFit() {
  const el = barLeftRef.value;
  if (!el) return;
  if (el.classList.contains('is-tight')) el.classList.remove('is-tight');
  if (el.scrollWidth > el.clientWidth + 1) el.classList.add('is-tight');
}

function scheduleBarMeasure() {
  if (barMeasureFrame) cancelAnimationFrame(barMeasureFrame);
  barMeasureFrame = requestAnimationFrame(() => {
    barMeasureFrame = 0;
    measureBarFit();
  });
}

onMounted(() => {
  scheduleBarMeasure();
  if (typeof ResizeObserver === 'undefined') return;
  barObserver = new ResizeObserver(() => scheduleBarMeasure());
  if (kimiCardRef.value) barObserver.observe(kimiCardRef.value);
  if (barRightRef.value) barObserver.observe(barRightRef.value);
});

onUnmounted(() => {
  barObserver?.disconnect();
  barObserver = null;
  if (barMeasureFrame) cancelAnimationFrame(barMeasureFrame);
});

onUnmounted(() => clearSuggest());

async function handlePickFiles() {
  await pickAttachments();
}

const isTouch = useIsTouch();
function focusComposer() {
  if (!isTouch.value && !store.subpage.show && !store.sessionSearchModal.show) composerControl.value?.focus();
}
onMounted(focusComposer);
watch(() => store.pendingWorkdir, focusComposer, { flush: 'post' });
const touchFileInputRef = ref<HTMLInputElement | null>(null);

function onAttachClick() {
  if (!isTouch.value) { handlePickFiles(); return; }
  touchFileInputRef.value?.click();
}

async function onScreenSnipClick() {
  const api = window.pywebview?.api;
  if (!api?.screen_snip_start) {
    store.notifyChat('桌面桥未就绪，无法使用截图');
    return;
  }
  try {
    const res = await api.screen_snip_start();
    if (res && !res.ok) store.notifyChat(res.msg || '截图启动失败');
  } catch {
    store.notifyChat('截图启动失败：桥接调用异常');
  }
}

async function onPickInputChange(e: Event) {
  const input = e.target as HTMLInputElement;
  const files = Array.from(input.files || []);
  input.value = '';
  if (files.length) await uploadFiles(files);
}

function handleSend() {
  if (store.currentSessionRunning) return;
  const text = inputVal.value;
  // 拖拽的附件还在等路径时不允许发送，避免把占位的假路径发给后端
  if (attachments.value.some(a => a.loading)) {
    store.notifyChat('附件路径加载中，请稍候…');
    return;
  }
  const itemsSnapshot = [...attachments.value];
  const paths = itemsSnapshot.map(a => a.path);
  if (!text.trim() && !paths.length) return;
  inputVal.value = '';
  clearAttachments();
  if (itemsSnapshot.length) store.sendMessage(text, paths, itemsSnapshot);
  else store.sendMessage(text, paths);
}

function handleKeydown(e: KeyboardEvent) {
  onKeydown(e);
  if (e.defaultPrevented) return;
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    handleSend();
  }
}
</script>

<style scoped>
.kimi-field {
  font-size: 15px;
  line-height: 1.6;
}
.kimi-empty-notice {
  width: 100%;
  max-width: var(--empty-col-width, 660px);
  margin-bottom: 12px;
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 8px 10px 8px 12px;
  border: 1px solid var(--xy-border, var(--border));
  border-radius: 10px;
  background: var(--xy-surface, var(--bg2));
  font-size: 12.5px;
  line-height: 1.55;
}
.kimi-empty-notice.is-error {
  border-color: color-mix(in srgb, var(--red) 45%, var(--xy-border, var(--border)));
}
.kimi-empty-notice-icon {
  flex-shrink: 0;
  color: var(--xy-text-3, var(--text-faint));
  display: inline-flex;
  align-items: center;
  height: 19px;
}
.kimi-empty-notice.is-error .kimi-empty-notice-icon {
  color: var(--red);
}
.kimi-empty-notice-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 8px;
}
.kimi-empty-notice-title {
  flex-shrink: 0;
  font-weight: 500;
  color: var(--xy-text-2, var(--text-dim));
}
.kimi-empty-notice-text {
  flex: 1;
  min-width: 0;
  color: var(--xy-text-2, var(--text-dim));
  white-space: pre-wrap;
  word-break: break-word;
}
.kimi-empty-notice-close {
  flex-shrink: 0;
  width: 22px;
  height: 22px;
  margin: -1px -2px -1px 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--xy-text-3, var(--text-faint));
  cursor: pointer;
}
.kimi-empty-notice-close:hover {
  background: var(--xy-hover, var(--bg3));
  color: var(--xy-text, var(--text));
}
.workdir-dropdown {
  z-index: 999;
  width: min(240px, calc(100vw - 16px));
  overflow-y: auto;
  background: var(--float-bg);
  border: 1px solid var(--border);
  border-radius: 12px;
  box-shadow: var(--xy-shadow-pop);
  padding: 6px;
  backdrop-filter: blur(14px);
  animation: fadein 0.15s cubic-bezier(0.16, 1, 0.3, 1);
}
.composer-sep {
  width: 1px;
  height: 14px;
  margin: 0 2px;
  background: var(--xy-border, var(--border));
  flex-shrink: 0;
}
.kimi-icon-btn {
  width: 28px;
  height: 28px;
  padding: 0 !important;
}
.workdir-item {
  padding: 9px 12px;
  border-radius: 8px;
  cursor: pointer;
  font-size: 13px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--text-dim);
  transition: 0.15s;
  user-select: none;
}
.workdir-item:hover,
.workdir-item.active {
  background: var(--bg3);
  color: var(--text);
}
.workdir-item .wd-label {
  flex: 1;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  display: flex;
  align-items: center;
  gap: 6px;
}
.workdir-item .wd-check {
  color: var(--accent);
  margin-left: 8px;
}
.model-chevron {
  color: var(--text-faint);
}
.workdir-sep {
  height: 1px;
  background: var(--border);
  margin: 5px 6px;
}
.model-icon {
  display: none;
}

.kimi-card {
  container-type: inline-size;
  container-name: composer;
}
.kimi-empty-container {
  container-type: inline-size;
  container-name: empty-page;
}
.kimi-empty-container {
  padding-left: 10px;
  padding-right: 10px;
}
.kimi-empty-container .kimi-title {
  line-height: 1.35;
  overflow-wrap: anywhere;
  font-size: 26px;
  text-align: center;
}
.companion-line {
  margin-top: 6px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--text-faint);
  text-align: center;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
@container empty-page (max-width: 460px) {
  .kimi-empty-container .kimi-title {
    font-size: 20px;
  }
  .kimi-empty-container .kimi-hero {
    margin-bottom: 16px;
  }
}
/* 左右按钮组：左侧工具类可收缩（必要时整组裁剪），右侧模型/发送恒完整可见。
   选择器带上 .kimi-card-bar 是为了盖过全局 `.kimi-card-bar > div{flex-shrink:0}` */
.kimi-card-bar .kimi-bar-left {
  display: flex;
  align-items: center;
  gap: 5px;
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
}
.kimi-card-bar .kimi-bar-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.kimi-card-bar .kimi-bar-left .kimi-pill-btn,
.kimi-card-bar .kimi-bar-right .kimi-pill-btn {
  padding-left: 8px;
  padding-right: 8px;
}
.kimi-card-bar .kimi-bar-left .permission-mode-btn {
  padding-left: 10px;
  padding-right: 10px;
}
.workdir-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.kimi-footer-workdir :deep(svg) { flex-shrink: 0; }
@container composer (max-width: 470px) {
  .kimi-footer-workdir .workdir-label,
  .kimi-footer-workdir :deep(svg:last-child) { display: none; }
  .kimi-footer-workdir { min-width: 28px; padding: 0 6px; }
}
.kimi-card-bar .kimi-bar-left.is-tight .permission-mode-btn .perm-label,
.kimi-card-bar .kimi-bar-left.is-tight .permission-mode-btn .permission-chevron {
  display: none;
}
.kimi-card-bar .kimi-bar-left.is-tight .perm-icon {
  display: inline-flex;
}
@container composer (max-width: 520px) {
  .model-chip .model-label,
  .model-chip .model-chevron {
    display: none;
  }
  .model-icon {
    display: inline-flex;
  }
}
@container composer (max-width: 470px) {
  .snip-pill {
    display: none;
  }
  .kimi-bar-right :deep(.reasoning-label),
  .kimi-bar-right :deep(.reasoning-chevron) {
    display: none;
  }
}
@container composer (max-width: 310px) {
  .kimi-bar-right :deep(.reasoning-button) {
    display: none;
  }
}
@container composer (max-width: 240px) {
  .kimi-card-bar .kimi-bar-left {
    gap: 6px;
  }
  .kimi-bar-left .kimi-pill-btn {
    padding-left: 8px;
    padding-right: 8px;
  }
}

@media (max-width: 768px) {
  .permission-mode-btn .perm-label,
  .permission-mode-btn .permission-chevron,
  .model-chip .model-label,
  .model-chip .model-chevron {
    display: none;
  }
  .perm-icon,
  .model-icon {
    display: inline-flex;
  }
}
</style>
