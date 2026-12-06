<template>
  <!-- Teleport 到 body：fixed 浮层必须逃离所在分区的 isolation 层叠上下文
       （composer 分区 z=5，否则往上弹时被 workspace(6)/会话工具栏(10) 盖住） -->
  <Teleport to="body">
    <div id="dropdown" :class="{ show: visible }" :style="styleObj" @click.stop>
      <div
        v-for="m in permModes"
        :key="m.v"
        class="dd-item"
        :title="m.desc"
        @click="selectMode(m.v)"
      >
        <span class="dd-dot" :style="{ background: m.c }"></span>
        {{ formatPermMode(m.v) }}
        <span v-if="store.permissionMode === m.v" class="ck"><AppIcon name="check" :size="13" :stroke-width="2.25" /></span>
      </div>
    </div>
  </Teleport>
</template>

<script setup lang="ts">
import { computed, ref, watch, onMounted, onUnmounted } from 'vue';
import AppIcon from './AppIcon.vue';
import { useAppStore } from '../stores/appStore';
import { formatPermMode } from '../utils/markdown';
import type { PermissionMode } from '../types/pywebview';

const props = defineProps<{
  visible: boolean;
  anchorEl: HTMLElement | null;
}>();

const emit = defineEmits(['close']);
const store = useAppStore();

const styleObj = ref<Record<string, string>>({});

const ALL_PERM_MODES: Array<{ v: PermissionMode; c: string; desc: string }> = [
  { v: 'confirm', c: 'var(--green)', desc: '工作区内查询自动放行；任何变更及工作区外访问需确认' },
  { v: 'accept_edits', c: 'var(--yellow, #f1fa8c)', desc: '工作区内普通编辑和构建自动放行；敏感操作及工作区外访问需确认' },
  { v: 'auto_decision', c: 'var(--xy-accent, var(--cyan, #58a6ff))', desc: '遇到权限、工作区外访问与提问交由 JEV 决策（支持单次或本任务放行）；灾难性硬拒绝，凭据写入仍由你确认' },
  { v: 'plan', c: 'var(--purple)', desc: '沙盒放开只读（可跨目录查资料与规划）；禁止任何修改、删除与变更命令' },
  { v: 'full', c: 'var(--red)', desc: '自动放行工作区内外非灾难性操作（系统安装目录与凭据写入除外）' },
];

const permModes = computed(() =>
  ALL_PERM_MODES.filter((m) => m.v !== 'auto_decision' || store.decisionEnabled),
);

async function selectMode(val: PermissionMode) {
  emit('close');
  if (val === store.permissionMode) return;
  if (val === 'full') {
    const agent = store.agentName || '星瑶';
    const ok = await store.askConfirm(
      '切换到完全访问模式',
      '高权限提醒 · 仅对当前会话生效',
      `开启后，${agent}将在当前会话自动执行工作区内外的文件读写、删除与命令操作（仅拦截灾难性命令、系统安装目录与凭据文件写入），不再逐次询问。\n\n确定要切换到「完全访问」吗？`,
      '确认开启',
      { tone: 'danger' },
    );
    if (!ok) return;
  }
  await store.setPermissionMode(val);
}

watch(() => props.visible, (newVal) => {
  if (newVal && props.anchorEl) {
    const r = props.anchorEl.getBoundingClientRect();
    const isBottomHalf = r.top > window.innerHeight / 2;

    if (isBottomHalf) {
      styleObj.value = {
        position: 'fixed',
        bottom: `${window.innerHeight - r.top + 8}px`,
        left: `${Math.max(10, r.left)}px`,
        top: 'auto',
      };
    } else {
      styleObj.value = {
        position: 'fixed',
        top: `${r.bottom + 8}px`,
        left: `${Math.max(10, r.left)}px`,
        bottom: 'auto',
      };
    }
  }
});

function onGlobalClick(e: MouseEvent) {
  if (props.visible && props.anchorEl && !props.anchorEl.contains(e.target as Node)) {
    emit('close');
  }
}

onMounted(() => {
  document.addEventListener('click', onGlobalClick);
});
onUnmounted(() => {
  document.removeEventListener('click', onGlobalClick);
});
</script>

<style scoped>
#dropdown {
  position: fixed;
  background: var(--float-bg);
  border: 1px solid var(--border);
  border-radius: 10px;
  box-shadow: 0 10px 30px rgba(0, 0, 0, 0.5);
  backdrop-filter: blur(14px);
  z-index: 999;
  min-width: 200px;
  display: none;
  padding: 5px;
}
#dropdown.show {
  display: block;
}
.dd-item {
  padding: 8px 12px;
  border-radius: 7px;
  cursor: pointer;
  font-size: 12.5px;
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-dim);
}
.dd-item:hover {
  background: var(--bg3);
  color: var(--text);
}
.dd-item .ck {
  margin-left: auto;
  color: var(--accent);
}
.dd-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}
</style>
