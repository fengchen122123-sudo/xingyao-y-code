<template>
  <MessageBubble v-if="group.userMsg" :msg="group.userMsg" :data-msg-id="group.userMsg?._msg_id ?? undefined" />

  <div v-if="hasAssistant || group.tail.length" class="xy-turn-wrap">
    <div v-if="hasAssistant" class="assistant-name">
      <b class="an-agent" :title="[turnModelName, tailMetricsTooltip].filter(Boolean).join(' · ')">{{ store.agentName }}</b>
      <span v-if="turnCancelled && !hasProcess" class="cancel-badge">已取消</span>
    </div>

    <div v-if="hasProcess" class="turn-fold" :class="{ 'is-open': expanded }">
      <button type="button" class="xy-process-head" :class="{ 'fold-head': !group.running }"
        :aria-expanded="expanded" :title="expanded ? '收起执行过程' : '展开执行过程'"
        @click="expanded = !expanded">
        <template v-if="group.running">
          <AppIcon name="loader" :size="13" class="xy-spin" />
          <span class="xy-shimmer-text" data-test="running-process-meta">{{ runningLabel }}</span>
        </template>
        <template v-else>
          <span v-if="group.state === 'error'" class="process-error">执行失败</span>
          <span v-else-if="group.state === 'cancelled'">已取消</span>
          <span v-if="totalDurationText" data-test="turn-total-duration">用时 {{ totalDurationText }}</span>
          <span v-else-if="group.state === 'completed'">执行过程</span>
        </template>
        <AppIcon :name="expanded ? 'chevron-down' : 'chevron-right'" :size="13" />
      </button>
      <div v-show="expanded" class="fold-body xy-process-body">
        <MessageBubble
          v-for="m in group.middle"
          :key="msgKey(m)"
          :msg="m"
          :show-name="false"
          :show-metrics="false"
          :show-streaming-speed="false"
        />
        <MessageBubble
          v-for="m in tailProcessMessages"
          :key="`tp-${msgKey(m)}`"
          :msg="m"
          :show-name="false"
          :show-metrics="false"
          :show-streaming-speed="false"
          :show-answer="false"
        />
        <ChangedFilesPanel
          v-if="!group.running && fileChanges.length"
          class="turn-changes"
          :changes="fileChanges"
          :undo-state="undoState"
          :turn-id="group.turnId"
        />
        <span v-if="!liveSpeedText && tailMetricsText" class="msg-metrics-bar"
          :title="tailMetricsTooltip" data-test="msg-metrics">{{ tailMetricsText }}</span>
      </div>
    </div>
    <span v-else-if="hasAssistant && totalDurationText" class="duration" data-test="turn-total-duration">
      用时 {{ totalDurationText }}
    </span>

    <AskUserAnswerRow
      v-for="record in askUserAnswers"
      :key="`ask-user-${record.callId}`"
      :record="record"
    />

    <MessageBubble
      v-for="m in group.tail"
      :key="msgKey(m)"
      :msg="m"
      :show-name="false"
      :show-metrics="false"
      :show-streaming-speed="false"
      :show-process="false"
    />

    <div v-if="showTurnActions || (!hasProcess && liveSpeedText)" class="xy-turn-footer">
      <div class="xy-turn-footer-left">
        <div v-if="showTurnActions" class="turn-action-bar" data-test="turn-action-bar">
          <button
            v-if="canRegenerate"
            type="button"
            class="turn-action-btn"
            title="重新生成"
            aria-label="重新生成"
            data-test="turn-regenerate-btn"
            :disabled="regenerating"
            @click="regenerateTurn"
          >
            <AppIcon name="refresh" :size="13" :stroke-width="1.85" :class="{ 'turn-action-spin': regenerating }" />
          </button>
          <button
            v-if="canCopyOutput"
            type="button"
            class="turn-action-btn"
            :class="{ copied: outputCopied }"
            :title="outputCopied ? '已复制' : '复制正文'"
            :aria-label="outputCopied ? '已复制' : '复制正文'"
            data-test="turn-copy-btn"
            @click="copyOutput"
          >
            <AppIcon :name="outputCopied ? 'check' : 'copy'" :size="13" :stroke-width="outputCopied ? 2.2 : 1.85" />
          </button>
        </div>
      </div>
      <span
        v-if="!hasProcess && liveSpeedText"
        class="msg-metrics-bar"
        title="当前输出速度"
        data-test="live-token-speed"
      >{{ liveSpeedText }}</span>
    </div>

    <div v-if="followupChips.length" class="turn-followup-chips" data-test="turn-followup-chips">
      <button
        v-for="(chip, idx) in followupChips"
        :key="`${idx}-${chip.label}`"
        type="button"
        class="turn-followup-chip"
        data-test="turn-followup-chip"
        :title="chip.prompt"
        :disabled="sendingFollowup"
        @click="sendFollowup(chip)"
      >
        <span class="tfc-label">{{ chip.label }}</span>
        <svg
          class="tfc-arrow"
          width="11"
          height="11"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="2"
          stroke-linecap="round"
          stroke-linejoin="round"
          aria-hidden="true"
        >
          <path d="M5 12h14" /><path d="m12 5 7 7-7 7" />
        </svg>
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue';
import AppIcon from './AppIcon.vue';
import AskUserAnswerRow from './AskUserAnswerRow.vue';
import ChangedFilesPanel from './ChangedFilesPanel.vue';
import MessageBubble from './MessageBubble.vue';
import { useAppStore, type FollowupSuggestion } from '../stores/appStore';
import { collectAskUserAnswers, type AskUserAnswerRecord } from '../utils/askUserRecord';
import { formatDuration, formatTokenSpeed, formatWorkTime } from '../utils/tokenSpeed';
import {
  collectFileChanges,
  msgKey,
  type TurnGroupInfo,
} from '../utils/turnGroups';

const props = withDefaults(defineProps<{
  group: TurnGroupInfo;
  isLast?: boolean;
  runningElapsedText?: string;
  finalWorkTimeText?: string;
}>(), {
  isLast: false,
  runningElapsedText: '',
  finalWorkTimeText: '',
});

const store = useAppStore();

const expanded = ref(false);
watch(
  [() => props.group.running, () => props.group.state, () => props.group.turnId],
  () => { expanded.value = props.group.running || props.group.state === 'error'; },
  { immediate: true },
);

const allAssistants = computed(() =>
  [...props.group.middle, ...props.group.tail].filter((m) => m.role === 'assistant'),
);
const hasAssistant = computed(() => allAssistants.value.length > 0);
const turnModelName = computed(() => {
  const firstWithModel = allAssistants.value.find((m) => m.model_name);
  return firstWithModel?.model_name || '';
});
const turnCancelled = computed(() => allAssistants.value.some((m) => m.cancelled));

// 已回答的 ask_user 记录：问题 + 用户回答（来自工具结果 JSON），
// 过程折叠时也保持可见，刷新历史后同样渲染。
const askUserAnswers = computed(() => {
  const records: AskUserAnswerRecord[] = [];
  for (const m of [...props.group.middle, ...props.group.tail]) {
    if (m.role !== 'assistant') continue;
    records.push(...collectAskUserAnswers(m.tool_calls));
  }
  return records;
});

function msgHasProcess(m: TurnGroupInfo['tail'][number]): boolean {
  if (m.role !== 'assistant') return false;
  if (m.reasoning_content && m.reasoning_content.trim()) return true;
  if (m.tool_calls && m.tool_calls.length > 0) return true;
  if (m.legacy_diffs && m.legacy_diffs.length > 0) return true;
  return false;
}

const tailProcessMessages = computed(() =>
  props.group.tail.filter((m) => msgHasProcess(m)),
);

const hasProcess = computed(() =>
  props.group.middle.length > 0 || tailProcessMessages.value.length > 0,
);

const activeSubagentCount = computed(() => {
  let count = 0;
  for (const m of allAssistants.value) {
    for (const c of m.tool_calls || []) {
      for (const t of c.subagent_tasks || []) {
        if (t.status === 'running' || t.status === 'queued') count += 1;
      }
    }
  }
  return count;
});

const liveSpeedText = computed(() => {
  if (!props.group.running) return '';
  const speed = Number(store.streamingSpeed) || 0;
  return speed > 0 ? formatTokenSpeed(speed) : '';
});

const runningLabel = computed(() => {
  const activity = activeSubagentCount.value ? `${activeSubagentCount.value} 个星舰运行中` : '执行中';
  return [activity, props.runningElapsedText, liveSpeedText.value].filter(Boolean).join(' · ');
});

const fileChanges = computed(() => collectFileChanges(props.group));

const undoState = computed(() => {
  const turnId = props.group.turnId;
  return turnId ? (store.turnUndoStates[turnId] ?? null) : null;
});

const lastAssistant = computed(() => {
  for (let i = props.group.tail.length - 1; i >= 0; i -= 1) {
    if (props.group.tail[i].role === 'assistant') return props.group.tail[i];
  }
  return null;
});

// 回合墙钟总时长：优先用结束时记在用户消息上的秒数，这样下一轮开始后
// 这一轮的总时长还在。最后一轮还没写入时，用页面计时器兜底。
const totalDurationText = computed(() => {
  if (props.group.running) return '';
  const stamped = props.group.userMsg?.turnElapsedS
    ?? [...props.group.middle, ...props.group.tail].find((m) => typeof m.turnElapsedS === 'number')?.turnElapsedS;
  if (typeof stamped === 'number' && stamped >= 0) return formatWorkTime(stamped);
  return props.finalWorkTimeText || '';
});

const tailMetricsText = computed(() => {
  const m = lastAssistant.value?.metrics;
  const total = totalDurationText.value;
  if (!m || (!m.token_speed && !m.completion_tokens && (!m.duration_s || total))) return '';
  const parts: string[] = [];
  if (m?.token_speed) parts.push(`${m.token_speed} t/s`);
  if (total) parts.push(total);
  else if (m?.duration_s) parts.push(formatDuration(m.duration_s));
  if (m?.completion_tokens) parts.push(`${m.completion_tokens.toLocaleString()} tokens`);
  return parts.join(' · ');
});

const tailMetricsTooltip = computed(() => {
  const m = lastAssistant.value?.metrics;
  const parts: string[] = [];
  if (totalDurationText.value) parts.push(`任务总时长: ${totalDurationText.value}`);
  if (!m) return parts.join(' · ');
  if (m.ttft_ms != null && m.ttft_ms > 0) parts.push(`首字延迟: ${m.ttft_ms}ms`);
  if (m.output_duration_s != null && m.output_duration_s > 0) parts.push(`生成耗时: ${m.output_duration_s}s`);
  if (m.duration_s != null && m.duration_s > 0) parts.push(`模型耗时: ${m.duration_s}s`);
  if (m.completion_tokens) parts.push(`输出: ${m.completion_tokens} tokens`);
  if (m.token_speed) parts.push(`平均速度: ${m.token_speed} t/s`);
  return parts.join(' · ');
});

const outputBodyText = computed(() =>
  props.group.tail
    .filter((m) => m.role === 'assistant' && m.content && m.content.trim())
    .map((m) => (m.content || '').trim())
    .join('\n\n'),
);

const canCopyOutput = computed(() => !props.group.running && outputBodyText.value.length > 0);
const canRegenerate = computed(() => {
  if (props.group.running) return false;
  const u = props.group.userMsg;
  if (!u || !u._msg_id) return false;
  return !!(u.content || '').trim() || !!(u.images && u.images.length);
});
const showTurnActions = computed(() =>
  !props.group.running && hasAssistant.value && (canRegenerate.value || canCopyOutput.value),
);

const outputCopied = ref(false);
let outputCopiedTimer: number | undefined;
onUnmounted(() => {
  if (outputCopiedTimer) window.clearTimeout(outputCopiedTimer);
});

async function copyTextToClipboard(text: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    document.body.removeChild(ta);
  }
}

async function copyOutput() {
  const text = outputBodyText.value;
  if (!text) return;
  await copyTextToClipboard(text);
  outputCopied.value = true;
  if (outputCopiedTimer) window.clearTimeout(outputCopiedTimer);
  outputCopiedTimer = window.setTimeout(() => { outputCopied.value = false; }, 1500);
}

const regenerating = ref(false);
async function regenerateTurn() {
  if (regenerating.value || !canRegenerate.value) return;
  const u = props.group.userMsg;
  if (!u) return;
  const text = (u.content || '').trim();
  regenerating.value = true;
  try {
    const paths: string[] = [];
    for (const url of u.images || []) {
      if (!url.startsWith('data:')) {
        paths.push(url);
        continue;
      }
      const saved = await store.saveClipboardImage(url);
      if (!saved) return;
      paths.push(saved);
    }
    await store.editUserMessage(u, text, paths);
  } finally {
    regenerating.value = false;
  }
}

const sendingFollowup = ref(false);
const followupChips = computed(() => {
  if (!props.isLast || props.group.running || store.running) return [];
  if (props.group.state !== 'completed' || turnCancelled.value || !hasAssistant.value) return [];
  return store.followupSuggestions || [];
});

async function sendFollowup(chip: FollowupSuggestion) {
  if (sendingFollowup.value || store.running) return;
  const prompt = String(chip.prompt || chip.label || '').trim();
  if (!prompt) return;
  sendingFollowup.value = true;
  store.followupSuggestions = [];
  try {
    await store.sendMessage(prompt);
  } finally {
    sendingFollowup.value = false;
  }
}
</script>

<style scoped>
.xy-turn-wrap {
  max-width: var(--chat-col-width);
  margin: 0 auto 20px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.xy-turn-wrap > :deep(.msg) {
  width: 100%;
  margin: 0;
}

.assistant-name {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--xy-text-3, var(--text-faint));
}
.assistant-name .an-agent {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--xy-text, var(--text));
}
.cancel-badge {
  font-size: 10.5px;
  color: var(--xy-amber, var(--orange));
  background: var(--xy-amber-soft, rgba(240, 136, 62, 0.12));
  border-radius: 6px;
  padding: 1px 7px;
}

.xy-process-head,
.duration {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  width: fit-content;
  color: var(--xy-text-3, var(--text-faint));
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  line-height: 24px;
}
.xy-process-head {
  background: transparent;
  border: 0;
  padding: 0;
  cursor: pointer;
}
.xy-process-head:hover { color: var(--xy-text, var(--text)); }
.process-error { color: var(--xy-rose, var(--red)); }
.xy-process-body {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.xy-process-body :deep(.msg) {
  margin: 0;
}

.xy-shimmer-text {
  font-weight: 500;
  background: linear-gradient(90deg, var(--xy-text-2, var(--text-dim)) 25%, var(--xy-text, var(--text)) 50%, var(--xy-text-2, var(--text-dim)) 75%);
  background-size: 200% 100%;
  -webkit-background-clip: text;
  background-clip: text;
  -webkit-text-fill-color: transparent;
  animation: xy-shimmer 2.6s linear infinite;
}
@keyframes xy-shimmer {
  0% { background-position: 200% 0; }
  100% { background-position: -200% 0; }
}
.xy-spin {
  color: var(--xy-accent, var(--accent));
  animation: xy-spin 1.1s linear infinite;
}
@keyframes xy-spin {
  to { transform: rotate(360deg); }
}

.turn-changes {
  max-width: var(--chat-col-width);
  margin: 2px 0 0;
}

.xy-turn-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 0 2px;
  font-size: 12px;
  color: var(--xy-text-3, var(--text-faint));
  user-select: none;
}
.xy-turn-footer-left {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.turn-action-bar {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}
.turn-action-btn {
  width: 24px;
  height: 24px;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--xy-text-3, var(--text-faint));
  cursor: pointer;
  transition: background 0.14s ease, color 0.14s ease, transform 0.1s ease;
}
.turn-action-btn:hover:not(:disabled) {
  background: var(--xy-hover, var(--bg2));
  color: var(--xy-text, var(--text-bright));
}
.turn-action-btn:active:not(:disabled) {
  transform: scale(0.94);
}
.turn-action-btn:focus-visible {
  outline: 2px solid var(--xy-accent, var(--accent));
  outline-offset: 1px;
}
.turn-action-btn.copied {
  color: var(--xy-green, var(--green));
  background: var(--xy-green-soft, rgba(22, 163, 74, 0.1));
}
.turn-action-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.turn-action-spin {
  animation: xy-spin 1s linear infinite;
}
.msg-metrics-bar {
  font-family: var(--mono);
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  color: var(--xy-text-3, var(--text-faint));
}
.turn-followup-chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding-top: 2px;
  animation: tfc-fadein 0.18s ease-out;
}
.turn-followup-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  max-width: 100%;
  padding: 0 13px;
  border-radius: 999px;
  border: 1px solid var(--xy-border, var(--border));
  background: var(--xy-bg, var(--bg));
  color: var(--xy-text, var(--text));
  font-family: inherit;
  font-size: 12.5px;
  line-height: 1;
  cursor: pointer;
  transition: background 0.15s, border-color 0.15s, color 0.15s;
}
.turn-followup-chip:hover:not(:disabled) {
  background: var(--xy-surface, var(--bg2));
  border-color: var(--xy-border-strong, var(--text-faint));
}
.turn-followup-chip:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.tfc-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tfc-arrow {
  flex-shrink: 0;
  color: var(--xy-text-3, var(--text-faint));
  transition: transform 0.15s, color 0.15s;
}
.turn-followup-chip:hover:not(:disabled) .tfc-arrow {
  color: var(--xy-text, var(--text));
  transform: translateX(2px);
}
@keyframes tfc-fadein {
  from {
    opacity: 0;
    transform: translateY(4px);
  }
  to {
    opacity: 1;
    transform: none;
  }
}
</style>
