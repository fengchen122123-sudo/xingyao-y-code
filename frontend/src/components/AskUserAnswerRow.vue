<template>
  <div
    class="aua-row"
    :class="{ 'is-open': open, 'is-cancelled': record.cancelled }"
    data-test="ask-user-answer"
  >
    <div
      class="aua-line"
      role="button"
      tabindex="0"
      :aria-expanded="open"
      :title="record.question"
      data-test="ask-user-answer-line"
      @click="toggle"
      @keydown.enter.prevent="toggle"
      @keydown.space.prevent="toggle"
    >
      <AppIcon class="aua-ico" name="message-square" :size="14" :stroke-width="2" />
      <span class="aua-question" data-test="ask-user-answer-question">{{ record.question }}</span>
      <span v-if="!record.cancelled" class="aua-answer" data-test="ask-user-answer-value">
        <span v-if="record.letter" class="aua-letter">{{ record.letter }}</span>
        <span class="aua-answer-text">{{ record.selected }}</span>
        <span v-if="record.custom" class="aua-tag">自定义</span>
        <span v-else-if="record.decidedBy === 'jev'" class="aua-tag is-amber">自动决策</span>
      </span>
      <span v-else class="aua-answer is-cancelled">未作答</span>
      <span
        class="aua-status"
        :class="{ 'is-done': !record.cancelled }"
        data-test="ask-user-answer-status"
      >
        <AppIcon v-if="!record.cancelled" name="check" :size="12" :stroke-width="2.4" />
        <span>{{ record.cancelled ? '未回答' : '已回答' }}</span>
      </span>
      <AppIcon
        class="aua-caret"
        :class="{ 'is-open': open }"
        name="chevron-down"
        :size="12"
        :stroke-width="2"
      />
    </div>

    <div v-if="open" class="aua-detail" data-test="ask-user-answer-detail">
      <div class="aua-detail-label">问题</div>
      <div class="aua-question-full" data-test="ask-user-answer-full-question">{{ record.question }}</div>

      <div class="aua-detail-label">你的回答</div>
      <div v-if="!record.cancelled" class="aua-answer-full">
        <span v-if="record.letter" class="aua-letter">{{ record.letter }}</span>
        <span class="aua-answer-full-text">{{ record.selected }}</span>
        <span v-if="record.custom" class="aua-tag">自定义</span>
        <span v-else-if="record.decidedBy === 'jev'" class="aua-tag is-amber">自动决策</span>
      </div>
      <div v-else class="aua-answer-full is-cancelled">已取消或超时，未作答</div>

      <div v-if="record.options.length" class="aua-options" data-test="ask-user-answer-options">
        <div
          v-for="(opt, i) in record.options"
          :key="i"
          class="aua-opt"
          :class="{ 'is-picked': isPicked(i) }"
          :data-test="`ask-user-answer-option-${i}`"
        >
          <span class="aua-letter">{{ letterOf(i) }}</span>
          <span class="aua-opt-text">{{ opt }}</span>
          <AppIcon
            v-if="isPicked(i)"
            class="aua-opt-check"
            name="check"
            :size="13"
            :stroke-width="2.4"
          />
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue';
import AppIcon from './AppIcon.vue';
import type { AskUserAnswerRecord } from '../utils/askUserRecord';

const props = defineProps<{
  record: AskUserAnswerRecord;
}>();

const open = ref(false);

function toggle() {
  open.value = !open.value;
}

function letterOf(index: number): string {
  return index >= 0 && index <= 25 ? String.fromCharCode(65 + index) : '';
}

function isPicked(index: number): boolean {
  return !props.record.custom && props.record.selectedIndex === index;
}
</script>

<style scoped>
.aua-row {
  width: 100%;
  max-width: var(--chat-col-width);
  margin: 0 auto;
  border: 1px solid var(--xy-border-strong, var(--border));
  border-radius: 10px;
  background: var(--xy-surface, var(--bg2));
  box-shadow: var(--xy-shadow-sm, none);
  overflow: hidden;
}

.aua-line {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 9px 14px;
  min-width: 0;
  cursor: pointer;
  outline: none;
  transition: background 0.14s ease;
}
.aua-line:hover {
  background: var(--xy-hover, var(--bg3));
}
.aua-line:focus-visible {
  outline: 2px solid var(--xy-accent, var(--accent));
  outline-offset: -2px;
}

.aua-ico {
  flex-shrink: 0;
  color: var(--xy-accent, var(--accent));
}

.aua-question {
  flex: 0 1 auto;
  max-width: 42%;
  font-size: 13px;
  font-weight: 600;
  color: var(--xy-text, var(--text-bright));
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.aua-answer {
  flex: 1 1 0;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 5px 10px;
  border-radius: 8px;
  background: var(--xy-accent-soft, var(--accent-soft));
  font-size: 12.5px;
  color: var(--xy-text, var(--text-bright));
}
.aua-answer.is-cancelled {
  flex: 1 1 0;
  padding: 4px 10px;
  background: transparent;
  border: 1px dashed var(--xy-border-strong, var(--border));
  color: var(--xy-text-3, var(--text-faint));
  font-size: 12px;
}

.aua-letter {
  flex-shrink: 0;
  width: 19px;
  height: 19px;
  border-radius: 5px;
  background: var(--xy-accent, var(--accent));
  color: var(--xy-accent-fg, #ffffff);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-family: var(--mono);
  font-size: 10.5px;
  font-weight: 600;
}

.aua-answer-text {
  flex: 1;
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.aua-tag {
  flex-shrink: 0;
  font-size: 11px;
  line-height: 1;
  padding: 3px 7px;
  border-radius: 999px;
  background: var(--xy-hover, rgba(255, 255, 255, 0.06));
  color: var(--xy-text-2, var(--text-dim));
  white-space: nowrap;
}
.aua-tag.is-amber {
  background: color-mix(in srgb, var(--xy-amber, var(--orange)) 16%, transparent);
  color: var(--xy-amber, var(--orange));
}

.aua-status {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  white-space: nowrap;
  color: var(--xy-text-3, var(--text-faint));
}
.aua-status.is-done {
  color: var(--xy-green, var(--green));
}

.aua-caret {
  flex-shrink: 0;
  color: var(--xy-text-3, var(--text-faint));
  transition: transform 0.15s ease;
}
.aua-caret.is-open {
  transform: rotate(180deg);
}

.aua-detail {
  border-top: 1px solid var(--xy-border, var(--border));
  background: var(--xy-canvas, var(--bg1));
  padding: 11px 14px 13px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.aua-detail-label {
  font-size: 11.5px;
  color: var(--xy-text-3, var(--text-faint));
}

.aua-question-full {
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--xy-text, var(--text-bright));
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.aua-answer-full {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 9px 12px;
  border-radius: 9px;
  background: var(--xy-accent-soft, var(--accent-soft));
  border: 1px solid color-mix(in srgb, var(--xy-accent, var(--accent)) 38%, transparent);
  font-size: 13px;
  line-height: 1.6;
  color: var(--xy-text, var(--text-bright));
}
.aua-answer-full .aua-letter {
  width: 22px;
  height: 22px;
  border-radius: 6px;
  font-size: 11.5px;
}
.aua-answer-full.is-cancelled {
  background: transparent;
  border: 1px dashed var(--xy-border-strong, var(--border));
  color: var(--xy-text-3, var(--text-faint));
}

.aua-answer-full-text {
  flex: 1;
  min-width: 0;
  padding-top: 1px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.aua-options {
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.aua-opt {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 8px 12px;
  border-radius: 9px;
  border: 1px solid var(--xy-border, var(--border));
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--xy-text-2, var(--text-dim));
}
.aua-opt .aua-letter {
  width: 20px;
  height: 20px;
  font-size: 11px;
  background: var(--xy-hover, var(--bg3));
  color: var(--xy-text-3, var(--text-faint));
}
.aua-opt.is-picked {
  background: var(--xy-accent-soft, var(--accent-soft));
  border-color: color-mix(in srgb, var(--xy-accent, var(--accent)) 38%, transparent);
  color: var(--xy-text, var(--text-bright));
}
.aua-opt.is-picked .aua-letter {
  background: var(--xy-accent, var(--accent));
  color: var(--xy-accent-fg, #ffffff);
}
.aua-opt-text {
  flex: 1;
  min-width: 0;
  padding-top: 1px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.aua-opt-check {
  flex-shrink: 0;
  margin-top: 3px;
  color: var(--xy-accent, var(--accent));
}

@media (max-width: 768px) {
  .aua-line {
    padding: 9px 11px;
    gap: 7px;
  }
  .aua-question {
    max-width: 34%;
  }
  .aua-status span {
    display: none;
  }
}
</style>
