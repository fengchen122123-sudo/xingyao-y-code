<template>
  <div v-if="items.length" class="attach-chips">
    <div
      v-for="a in items"
      :key="a.path"
      class="attach-chip"
      :class="{ loading: a.loading, clickable: !!a.thumb, 'image-only': isImageChip(a) }"
      :title="a.loading ? a.name + '（加载中…）' : a.path"
      @click="a.thumb && $emit('open', a.path)"
    >
      <img v-if="!a.loading && a.thumb" class="ac-thumb" :src="a.thumb" alt="" @error="onThumbError(a)" />
      <span
        v-else
        class="ac-icon"
        :class="`cat-${badgeOf(a).category}`"
        aria-hidden="true"
      >
        <AppIcon :name="badgeOf(a).icon" :size="15" :stroke-width="1.85" />
      </span>
      <span v-if="!isImageChip(a)" class="ac-text">
        <span class="ac-name">{{ a.name }}</span>
        <span class="ac-meta">
          <template v-if="a.loading">上传中…</template>
          <template v-else>
            <span class="ac-ext">{{ badgeOf(a).extLabel }}</span>
            <template v-if="formatFileSize(a.size)">
              <span class="ac-dot" aria-hidden="true">·</span>
              <span class="ac-size">{{ formatFileSize(a.size) }}</span>
            </template>
          </template>
        </span>
      </span>
      <span v-if="a.loading" class="ac-progress"></span>
      <button class="ac-remove" title="移除附件" aria-label="移除附件" @click.stop="$emit('remove', a.path)">
        <AppIcon name="x" :size="11.5" :stroke-width="2.2" />
      </button>
    </div>
  </div>
</template>

<script setup lang="ts">
import AppIcon from './AppIcon.vue';
import type { AttachmentItem } from '../composables/useAttachments';
import { fileBadgeVisual, formatFileSize } from '../utils/fileIcon';

defineProps<{ items: AttachmentItem[] }>();
defineEmits<{ (e: 'remove', path: string): void; (e: 'open', path: string): void }>();

function badgeOf(a: AttachmentItem) {
  return fileBadgeVisual(a.name, a.ext);
}

// 图片附件只展示缩略图：隐藏文件名与大小，保持卡片紧凑（hover 的 title 仍显示完整路径）
function isImageChip(a: AttachmentItem): boolean {
  return !a.loading && !!a.thumb;
}

// 缩略图 URL 加载失败：回退显示图标（thumb 清空后模板走 v-else 分支）
function onThumbError(a: AttachmentItem) {
  a.thumb = undefined;
}
</script>

<style scoped>
.attach-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 8px;
}
.attach-chip {
  position: relative;
  display: flex;
  align-items: center;
  gap: 9px;
  background: var(--xy-surface, var(--bg1));
  border: 1px solid var(--xy-border-strong, var(--border));
  border-radius: 10px;
  padding: 6px 28px 6px 7px;
  max-width: 260px;
  min-width: 0;
  box-shadow: var(--xy-shadow-sm, none);
  transition: border-color 0.15s ease, background-color 0.15s ease;
}
.attach-chip:hover {
  border-color: var(--xy-text-3, var(--text-faint));
}
.ac-thumb {
  width: 42px;
  height: 42px;
  border-radius: 7px;
  object-fit: cover;
  flex-shrink: 0;
  background: var(--bg3);
}
.attach-chip.clickable {
  cursor: pointer;
}
/* 纯图卡片：只留缩略图，去掉文字占位后的内边距，让图更紧凑 */
.attach-chip.image-only {
  padding: 4px;
  border-radius: 10px;
}
.attach-chip.image-only .ac-remove {
  top: 3px;
  right: 3px;
  transform: none;
  width: 17px;
  height: 17px;
  background: rgba(15, 23, 42, 0.62);
  color: #fff;
  opacity: 0;
  transition: opacity 0.15s ease, background-color 0.15s ease;
}
.attach-chip.image-only .ac-remove:hover {
  background: rgba(15, 23, 42, 0.84);
  color: #fff;
}
.attach-chip.image-only:hover .ac-remove {
  opacity: 1;
}
.attach-chip.clickable:hover {
  border-color: var(--xy-accent, var(--accent));
}
.ac-icon {
  width: 30px;
  height: 30px;
  border-radius: 7px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  background: rgba(113, 113, 122, 0.12);
  color: var(--xy-text-2, var(--text-dim));
}
.ac-icon.cat-script {
  background: rgba(13, 148, 136, 0.12);
  color: #0d9488;
}
.ac-icon.cat-code {
  background: rgba(37, 99, 235, 0.12);
  color: #2563eb;
}
.ac-icon.cat-pdf {
  background: rgba(220, 38, 38, 0.11);
  color: #dc2626;
}
.ac-icon.cat-doc {
  background: rgba(2, 132, 199, 0.12);
  color: #0284c7;
}
.ac-icon.cat-sheet {
  background: rgba(22, 163, 74, 0.12);
  color: #16a34a;
}
.ac-icon.cat-slide {
  background: rgba(234, 88, 12, 0.12);
  color: #ea580c;
}
.ac-icon.cat-data {
  background: rgba(124, 58, 237, 0.12);
  color: #7c3aed;
}
.ac-icon.cat-archive {
  background: rgba(217, 119, 6, 0.12);
  color: #d97706;
}
.ac-icon.cat-image {
  background: rgba(14, 165, 233, 0.12);
  color: #0284c7;
}
.ac-icon.cat-audio {
  background: rgba(147, 51, 234, 0.12);
  color: #9333ea;
}
.ac-icon.cat-video {
  background: rgba(219, 39, 119, 0.12);
  color: #db2777;
}
.ac-text {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
  line-height: 1.3;
}
.ac-name {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--xy-text, var(--text));
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ac-meta {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  color: var(--xy-text-3, var(--text-faint));
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.ac-ext {
  letter-spacing: 0.02em;
}
.ac-dot {
  opacity: 0.65;
}
.ac-remove {
  position: absolute;
  top: 50%;
  right: 6px;
  transform: translateY(-50%);
  width: 18px;
  height: 18px;
  border: none;
  background: transparent;
  color: var(--xy-text-3, var(--text-faint));
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  padding: 0;
  transition: background-color 0.14s ease, color 0.14s ease;
}
.ac-remove:hover {
  background: var(--xy-hover, var(--bg3));
  color: var(--xy-text, var(--text));
}
.attach-chip.loading {
  border-color: var(--xy-accent, var(--accent));
  padding-bottom: 9px;
}
.ac-progress {
  position: absolute;
  left: 8px;
  right: 8px;
  bottom: 3px;
  height: 2px;
  border-radius: 1px;
  background: var(--bg3);
  overflow: hidden;
}
.ac-progress::after {
  content: '';
  position: absolute;
  top: 0;
  width: 40%;
  height: 100%;
  border-radius: 1px;
  background: var(--xy-accent, var(--accent));
  animation: ac-progress-slide 1s ease-in-out infinite;
}
@keyframes ac-progress-slide {
  0% { left: -40%; }
  100% { left: 100%; }
}
</style>
