<template>
  <div ref="rootEl" class="ss-root">
    <button
      type="button"
      class="ss-trigger"
      :class="{ 'ss-open': open, 'ss-placeholder': !displayLabel }"
      :data-test="dataTest || undefined"
      :disabled="disabled"
      aria-haspopup="listbox"
      :aria-expanded="open"
      @click="toggle"
      @keydown.down.prevent="openPanel"
      @keydown.esc="close"
    >
      <span class="ss-trigger-text">{{ displayLabel || placeholder }}</span>
      <AppIcon class="ss-caret" name="chevron-down" :size="13" :stroke-width="2" />
    </button>

    <div v-if="open" class="ss-panel" :class="{ 'ss-up': opensUp }">
      <input
        ref="searchEl"
        v-model="keyword"
        class="ss-search"
        type="text"
        :placeholder="searchPlaceholder"
        @keydown.down.prevent="moveActive(1)"
        @keydown.up.prevent="moveActive(-1)"
        @keydown.enter.prevent="chooseActive"
        @keydown.esc.stop.prevent="close"
      />
      <div ref="listEl" class="ss-list" role="listbox">
        <button
          v-for="(opt, i) in filtered"
          :key="opt.value"
          type="button"
          class="ss-item"
          :class="{ 'ss-active': i === activeIndex, 'ss-selected': opt.value === modelValue }"
          role="option"
          :aria-selected="opt.value === modelValue"
          @mouseenter="activeIndex = i"
          @mousedown.prevent="choose(opt)"
        >
          <span class="ss-item-label">{{ opt.label }}</span>
          <span v-if="opt.hint" class="ss-item-hint">{{ opt.hint }}</span>
        </button>
        <p v-if="!filtered.length" class="ss-empty">{{ emptyHint }}</p>
      </div>
      <div class="ss-foot">
        <span>共 {{ options.length }} 个{{ keyword.trim() ? ` · 匹配 ${filtered.length} 个` : '' }}</span>
        <span class="ss-foot-keys">↑↓ 选择 · Enter 确认</span>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import AppIcon from './AppIcon.vue';

export interface SearchableOption {
  value: string;
  label: string;
  hint?: string;
}

const props = withDefaults(defineProps<{
  modelValue?: string;
  options: SearchableOption[];
  placeholder?: string;
  searchPlaceholder?: string;
  emptyHint?: string;
  dataTest?: string;
  disabled?: boolean;
}>(), {
  modelValue: '',
  placeholder: '请选择',
  searchPlaceholder: '搜索…',
  emptyHint: '没有匹配项',
  dataTest: '',
  disabled: false,
});

const emit = defineEmits<{
  (e: 'update:modelValue', value: string): void;
  (e: 'select', value: string): void;
}>();

// 面板高度估算：搜索结果列表 224px + 搜索框 + 底栏，用于判定向上还是向下展开
const PANEL_ESTIMATED_HEIGHT = 300;

const rootEl = ref<HTMLElement | null>(null);
const searchEl = ref<HTMLInputElement | null>(null);
const listEl = ref<HTMLElement | null>(null);
const open = ref(false);
const opensUp = ref(false);
const keyword = ref('');
const activeIndex = ref(0);

const displayLabel = computed(() => {
  const hit = props.options.find((opt) => opt.value === props.modelValue);
  // 手动输入的模型 ID 不在候选里时仍回显，避免下拉框显示成空占位
  return hit ? hit.label : props.modelValue || '';
});

const filtered = computed(() => {
  const kw = keyword.value.trim().toLowerCase();
  if (!kw) return props.options;
  return props.options.filter((opt) =>
    opt.value.toLowerCase().includes(kw) || opt.label.toLowerCase().includes(kw));
});

watch(filtered, () => {
  activeIndex.value = 0;
});

async function ensureActiveVisible() {
  await nextTick();
  const items = listEl.value?.querySelectorAll<HTMLElement>('.ss-item');
  const el = items?.[activeIndex.value];
  if (el && typeof el.scrollIntoView === 'function') {
    el.scrollIntoView({ block: 'nearest' });
  }
}

function openPanel() {
  if (props.disabled || open.value) return;
  keyword.value = '';
  activeIndex.value = 0;
  open.value = true;
  const rect = rootEl.value?.getBoundingClientRect();
  if (rect) {
    const spaceBelow = window.innerHeight - rect.bottom;
    // 下方放不下面板且上方更宽敞时向上展开，避免浮层越过窗口底边
    opensUp.value = spaceBelow < PANEL_ESTIMATED_HEIGHT && rect.top > spaceBelow;
  }
  nextTick(() => searchEl.value?.focus());
}

function close() {
  open.value = false;
  keyword.value = '';
}

function toggle() {
  if (open.value) close();
  else openPanel();
}

function moveActive(step: number) {
  if (!open.value) {
    openPanel();
    return;
  }
  const total = filtered.value.length;
  if (!total) return;
  activeIndex.value = (activeIndex.value + step + total) % total;
  ensureActiveVisible();
}

function chooseActive() {
  const opt = filtered.value[activeIndex.value];
  if (opt) choose(opt);
}

function choose(opt: SearchableOption) {
  emit('update:modelValue', opt.value);
  emit('select', opt.value);
  close();
}

function onDocumentPointerDown(event: Event) {
  if (!open.value) return;
  const target = event.target as Node | null;
  if (target && rootEl.value?.contains(target)) return;
  close();
}

onMounted(() => document.addEventListener('mousedown', onDocumentPointerDown, true));
onBeforeUnmount(() => document.removeEventListener('mousedown', onDocumentPointerDown, true));
</script>

<style scoped>
.ss-root { position: relative; width: 100%; }
.ss-trigger {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-height: 38px;
  box-sizing: border-box;
  padding: 0 10px 0 12px;
  border: 1px solid var(--xy-border, var(--border));
  border-radius: 9px;
  background: var(--xy-surface, var(--bg2));
  color: var(--xy-text, var(--text));
  font-size: 13px;
  text-align: left;
  cursor: pointer;
  transition: border-color .15s ease, background .15s ease;
}
.ss-trigger:hover { border-color: var(--xy-text-3, var(--text-faint)); }
.ss-trigger:focus-visible { outline: none; border-color: var(--xy-accent, var(--accent)); }
.ss-trigger.ss-open {
  border-color: var(--xy-accent, var(--accent));
  background: var(--xy-card, var(--bg1));
}
.ss-trigger:disabled { opacity: .6; cursor: not-allowed; }
.ss-trigger-text {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--mono);
  font-size: 12.5px;
}
.ss-trigger.ss-placeholder .ss-trigger-text {
  font-family: inherit;
  font-size: 13px;
  color: var(--xy-text-3, var(--text-faint));
}
.ss-caret {
  flex-shrink: 0;
  color: var(--xy-text-3, var(--text-faint));
  transition: transform .15s ease;
}
.ss-trigger.ss-open .ss-caret { transform: rotate(180deg); }

.ss-panel {
  position: absolute;
  left: 0;
  right: 0;
  top: calc(100% + 6px);
  z-index: 40;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--xy-border-strong, var(--border));
  border-radius: 10px;
  background: var(--xy-card, var(--bg2));
  box-shadow: var(--xy-shadow-pop, 0 14px 34px rgba(0, 0, 0, .28));
}
.ss-panel.ss-up { top: auto; bottom: calc(100% + 6px); }
.ss-search {
  flex-shrink: 0;
  border: 0;
  border-bottom: 1px solid var(--xy-border, var(--border));
  background: transparent;
  padding: 9px 12px;
  color: var(--xy-text, var(--text));
  font-size: 12.5px;
  outline: none;
}
.ss-search::placeholder { color: var(--xy-text-3, var(--text-faint)); }
.ss-list {
  max-height: 224px;
  overflow-y: auto;
  padding: 4px;
}
.ss-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  padding: 7px 9px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--xy-text-2, var(--text-dim));
  font-size: 12.5px;
  text-align: left;
  cursor: pointer;
}
.ss-item.ss-active { background: var(--bg3); color: var(--xy-text, var(--text)); }
.ss-item.ss-selected .ss-item-label { color: var(--xy-accent, var(--accent)); }
.ss-item-label {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--mono);
}
.ss-item-hint { flex-shrink: 0; font-size: 11px; color: var(--xy-text-3, var(--text-faint)); }
.ss-empty {
  margin: 0;
  padding: 14px 12px;
  text-align: center;
  font-size: 12px;
  color: var(--xy-text-3, var(--text-faint));
}
.ss-foot {
  flex-shrink: 0;
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 10px;
  border-top: 1px solid var(--xy-border, var(--border));
  color: var(--xy-text-3, var(--text-faint));
  font-size: 10.5px;
}
</style>
