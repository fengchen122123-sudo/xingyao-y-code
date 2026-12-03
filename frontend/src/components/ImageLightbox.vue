<template>
  <div
    v-if="store.lightbox.show"
    class="lightbox-mask"
    @click="store.closeLightbox()"
    @wheel.prevent="onWheel"
  >
    <button class="lb-close" title="关闭 (Esc)" @click.stop="store.closeLightbox()">
      <AppIcon name="x" :size="16" :stroke-width="2" />
    </button>
    <button
      v-if="canCopy"
      class="lb-copy"
      :class="{ done: copyState === 'done', failed: copyState === 'error' }"
      :title="copyState === 'done' ? '已复制' : copyState === 'error' ? '复制失败' : '复制原图'"
      :disabled="copyState === 'copying'"
      @click.stop="copyImage"
    >
      <AppIcon :name="copyState === 'done' ? 'check' : 'copy'" :size="15" :stroke-width="2" />
    </button>
    <button
      v-if="store.lightbox.images.length > 1"
      class="lb-nav prev"
      title="上一张 (←)"
      @click.stop="store.lightboxNav(-1)"
    ><AppIcon name="chevron-left" :size="22" :stroke-width="2" /></button>
    <div
      v-if="isCurrentSvg"
      class="lb-svg"
      :style="imgStyle"
      v-html="currentImage"
      @click.stop
      @dblclick.stop="resetView"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @pointercancel="onPointerUp"
    ></div>
    <img
      v-else
      class="lb-img"
      :src="currentImage"
      :style="imgStyle"
      alt="查看图片"
      @click.stop
      @dblclick.stop="resetView"
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @pointercancel="onPointerUp"
    >
    <button
      v-if="store.lightbox.images.length > 1"
      class="lb-nav next"
      title="下一张 (→)"
      @click.stop="store.lightboxNav(1)"
    ><AppIcon name="chevron-right" :size="22" :stroke-width="2" /></button>
    <div v-if="store.lightbox.images.length > 1" class="lb-counter">
      {{ store.lightbox.index + 1 }} / {{ store.lightbox.images.length }}
    </div>
    <div v-if="zoom !== 1" class="lb-zoom">{{ Math.round(zoom * 100) }}%</div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import AppIcon from './AppIcon.vue';
import { useAppStore } from '../stores/appStore';

const store = useAppStore();

const currentImage = computed(() => store.lightbox.images[store.lightbox.index] ?? '');
const isCurrentSvg = computed(() => currentImage.value.trimStart().startsWith('<svg'));

const zoom = ref(1);
const panX = ref(0);
const panY = ref(0);
const dragging = ref(false);
let dragStartX = 0;
let dragStartY = 0;
let dragBaseX = 0;
let dragBaseY = 0;

const ZOOM_MIN = 0.5;
const ZOOM_MAX = 6;
const ZOOM_STEP = 1.2;

function resetView() {
  zoom.value = 1;
  panX.value = 0;
  panY.value = 0;
  dragging.value = false;
}

function clampZoom(v: number): number {
  return Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, Math.round(v * 10000) / 10000));
}

function onWheel(e: WheelEvent) {
  zoom.value = clampZoom(zoom.value * (e.deltaY < 0 ? ZOOM_STEP : 1 / ZOOM_STEP));
}

function onPointerDown(e: PointerEvent) {
  if (zoom.value <= 1) return;
  dragging.value = true;
  dragStartX = e.clientX;
  dragStartY = e.clientY;
  dragBaseX = panX.value;
  dragBaseY = panY.value;
  const el = e.currentTarget as HTMLElement;
  if (el.setPointerCapture) {
    try { el.setPointerCapture(e.pointerId); } catch { }
  }
}

function onPointerMove(e: PointerEvent) {
  if (!dragging.value) return;
  panX.value = dragBaseX + (e.clientX - dragStartX);
  panY.value = dragBaseY + (e.clientY - dragStartY);
}

function onPointerUp() {
  dragging.value = false;
}

// 拖动中禁用 transition，避免平移滞后；滚轮缩放/复位走 0.15s 缓动
const imgStyle = computed(() => ({
  transform: `translate(${panX.value}px, ${panY.value}px) scale(${zoom.value})`,
  transition: dragging.value ? 'none' : 'transform 0.15s ease',
  cursor: zoom.value > 1 ? (dragging.value ? 'grabbing' : 'grab') : 'default',
}));

watch(() => [store.lightbox.show, store.lightbox.index], resetView);

// 复制原图：把当前图片地址交给后端读原文件写入剪贴板（支持媒体 URL / dataURL）
const copyState = ref<'idle' | 'copying' | 'done' | 'error'>('idle');
// SVG 是内联文本，没有可复制的位图源，直接不提供复制入口
const canCopy = computed(() => !isCurrentSvg.value && !!currentImage.value);

async function copyImage() {
  if (copyState.value === 'copying') return;
  const reset = () => {
    window.setTimeout(() => { copyState.value = 'idle'; }, 1500);
  };
  const api = (window as any).pywebview?.api;
  if (!api?.copy_image_to_clipboard) {
    copyState.value = 'error';
    reset();
    return;
  }
  copyState.value = 'copying';
  try {
    const res = await api.copy_image_to_clipboard(currentImage.value);
    copyState.value = res?.ok ? 'done' : 'error';
  } catch {
    copyState.value = 'error';
  }
  reset();
}

function onKeydown(e: KeyboardEvent) {
  if (!store.lightbox.show) return;
  if (e.key === 'Escape') store.closeLightbox();
  else if (e.key === 'ArrowLeft') store.lightboxNav(-1);
  else if (e.key === 'ArrowRight') store.lightboxNav(1);
}

onMounted(() => document.addEventListener('keydown', onKeydown));
onUnmounted(() => document.removeEventListener('keydown', onKeydown));
</script>

<style scoped>
.lightbox-mask {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.82);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 1500;
  backdrop-filter: blur(3px);
}
.lb-img {
  max-width: 90vw;
  max-height: 88vh;
  object-fit: contain;
  border-radius: 8px;
  box-shadow: 0 20px 80px rgba(0, 0, 0, 0.6);
  user-select: none;
  -webkit-user-drag: none;
}
.lb-svg {
  max-width: 90vw;
  max-height: 88vh;
  display: flex;
  align-items: center;
  justify-content: center;
  user-select: none;
  background: var(--bg2);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 24px;
  box-shadow: 0 20px 80px rgba(0, 0, 0, 0.6);
}
.lb-svg :deep(svg) {
  max-width: 100%;
  max-height: calc(88vh - 48px);
}
.lb-close {
  position: absolute;
  top: 18px;
  right: 22px;
  width: 36px;
  height: 36px;
  border-radius: 50%;
  border: none;
  background: rgba(255, 255, 255, 0.12);
  color: #fff;
  font-size: 16px;
  cursor: pointer;
}
.lb-close:hover {
  background: rgba(255, 255, 255, 0.25);
}
.lb-copy {
  position: absolute;
  top: 18px;
  right: 68px;
  width: 36px;
  height: 36px;
  border-radius: 50%;
  border: none;
  background: rgba(255, 255, 255, 0.12);
  color: #fff;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: background 0.15s, color 0.15s;
}
.lb-copy:hover {
  background: rgba(255, 255, 255, 0.25);
}
.lb-copy[disabled] {
  opacity: 0.6;
  cursor: default;
}
.lb-copy.done {
  background: rgba(80, 200, 120, 0.35);
}
.lb-copy.failed {
  background: rgba(220, 80, 80, 0.35);
}
.lb-nav {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  width: 44px;
  height: 44px;
  border-radius: 50%;
  border: none;
  background: rgba(255, 255, 255, 0.12);
  color: #fff;
  font-size: 26px;
  line-height: 1;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
}
.lb-nav:hover {
  background: rgba(255, 255, 255, 0.25);
}
.lb-nav.prev {
  left: 22px;
}
.lb-nav.next {
  right: 22px;
}
.lb-counter {
  position: absolute;
  bottom: 20px;
  left: 50%;
  transform: translateX(-50%);
  color: rgba(255, 255, 255, 0.75);
  font-size: 13px;
  background: rgba(0, 0, 0, 0.4);
  border-radius: 12px;
  padding: 3px 12px;
}
.lb-zoom {
  position: absolute;
  bottom: 20px;
  right: 22px;
  color: rgba(255, 255, 255, 0.85);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  background: rgba(0, 0, 0, 0.4);
  border-radius: 12px;
  padding: 3px 12px;
}
</style>
