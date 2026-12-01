<template>
  <div
    ref="elRef"
    class="ce-input"
    :class="{ 'is-empty': isEmpty }"
    contenteditable="true"
    role="textbox"
    aria-multiline="true"
    :data-placeholder="placeholder || ''"
    :style="rootStyle"
    @input="onInput"
    @keydown="onKeydown"
    @paste="onPaste"
    @mousedown="onMouseDown"
    @compositionstart="onCompositionStart"
    @compositionend="onCompositionEnd"
    @blur="onBlur"
  ></div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { ICON_PATHS } from './iconPaths';
import { splitRefSegments, refDisplayName, type RefKind } from '../utils/composerRefs';

const props = defineProps<{
  modelValue: string;
  placeholder?: string;
  height?: number | null;
  minHeight?: number;
  skillIds?: string[];
  commandIds?: string[];
}>();

const emit = defineEmits<{
  'update:modelValue': [value: string];
  input: [];
  keydown: [event: KeyboardEvent];
  submit: [];
  paste: [event: ClipboardEvent];
}>();

const CHIP_CLASS = 'ce-chip';

// 默认基准高度（与 .ce-input 的 min-height 同值）：高度固定后内容超出走框内滚动，
// 不再随输入行数撑高；拖拽把手或空状态大输入框会传入更大的基准值
const DEFAULT_INPUT_HEIGHT = 46;

const CHIP_ICON: Record<RefKind, string> = {
  session: ICON_PATHS['message-square'],
  file: ICON_PATHS.file,
  skill: ICON_PATHS.sparkle,
  command: ICON_PATHS.command,
};

const CHIP_TITLE: Record<RefKind, string> = {
  session: '引用的对话',
  file: '引用的文件',
  skill: '调用的技能',
  command: '执行的命令',
};

const elRef = ref<HTMLElement | null>(null);
const isEmpty = ref(!props.modelValue);
let composing = false;

const rootStyle = computed(() => {
  const style: Record<string, string> = {};
  // 高度固定：输入内容变多也不撑高，超出部分交给内部滚动条。
  // 显式写内联值而不依赖样式表，便于主题覆盖与行为验证
  style.height = `${props.height ?? props.minHeight ?? DEFAULT_INPUT_HEIGHT}px`;
  if (props.minHeight != null) style.minHeight = `${props.minHeight}px`;
  return style;
});

function isChip(node: Node | null | undefined): node is HTMLElement {
  return (
    !!node &&
    node.nodeType === Node.ELEMENT_NODE &&
    (node as HTMLElement).classList.contains(CHIP_CLASS)
  );
}

/** DOM → 文本：文本节点取文本、胶囊取原始 token、br/块级元素按换行兜底 */
function collect(node: Node): string {
  let out = '';
  node.childNodes.forEach(child => {
    if (child.nodeType === Node.TEXT_NODE) {
      out += child.textContent || '';
      return;
    }
    if (isChip(child)) {
      out += child.dataset.cref || '';
      return;
    }
    if (child.nodeName === 'BR') {
      out += '\n';
      return;
    }
    if (child.nodeName === 'DIV' || child.nodeName === 'P') {
      out += '\n' + collect(child);
      return;
    }
    out += collect(child);
  });
  return out;
}

/** 单个节点在文本坐标里的长度（必须与 collect 的拼接口径一致） */
function nodeLen(node: Node): number {
  if (node.nodeType === Node.TEXT_NODE) return (node.textContent || '').length;
  if (isChip(node)) return (node.dataset.cref || '').length;
  if (node.nodeName === 'BR') return 1;
  if (node.nodeName === 'DIV' || node.nodeName === 'P') return 1 + collect(node).length;
  return collect(node).length;
}

function createChip(raw: string, kind: RefKind): HTMLElement {
  const chip = document.createElement('span');
  chip.className = `${CHIP_CLASS} ${CHIP_CLASS}-${kind}`;
  chip.contentEditable = 'false';
  chip.dataset.cref = raw;
  chip.title = `${CHIP_TITLE[kind]}：${refDisplayName(raw)}`;

  const icon = document.createElement('span');
  icon.className = `${CHIP_CLASS}-icon`;
  icon.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${CHIP_ICON[kind]}</svg>`;

  const label = document.createElement('span');
  label.className = `${CHIP_CLASS}-label`;
  label.textContent = refDisplayName(raw);

  chip.append(icon, label);
  return chip;
}

function render(text: string) {
  const el = elRef.value;
  if (!el) return;
  el.textContent = '';
  const frag = document.createDocumentFragment();
  for (const seg of splitRefSegments(text, props.skillIds, props.commandIds)) {
    if (seg.kind === 'ref') frag.appendChild(createChip(seg.text, seg.refKind));
    else if (seg.text) frag.appendChild(document.createTextNode(seg.text));
  }
  el.appendChild(frag);
  isEmpty.value = text.length === 0;
}

function locatePoint(root: HTMLElement, offset: number): { node: Node; offset: number } {
  let acc = 0;
  const kids = Array.from(root.childNodes);
  for (let i = 0; i < kids.length; i++) {
    const child = kids[i];
    const len = nodeLen(child);
    if (child.nodeType === Node.TEXT_NODE ? offset <= acc + len : offset < acc + len) {
      if (child.nodeType === Node.TEXT_NODE) {
        const max = (child.textContent || '').length;
        return { node: child, offset: Math.max(0, Math.min(offset - acc, max)) };
      }
      return { node: root, offset: i };
    }
    acc += len;
  }
  return { node: root, offset: kids.length };
}

function offsetOfPoint(root: Node, container: Node, offset: number): number {
  let acc = 0;
  function walk(node: Node): boolean {
    if (node === container) {
      if (node.nodeType === Node.TEXT_NODE) {
        acc += offset;
        return true;
      }
      const kids = Array.from(node.childNodes);
      for (let i = 0; i < offset && i < kids.length; i++) acc += nodeLen(kids[i]);
      return true;
    }
    if (node.nodeType === Node.TEXT_NODE) {
      acc += (node.textContent || '').length;
      return false;
    }
    if (isChip(node)) {
      acc += (node.dataset.cref || '').length;
      return false;
    }
    if (node.nodeName === 'BR') {
      acc += 1;
      return false;
    }
    for (const child of Array.from(node.childNodes)) {
      if (walk(child)) return true;
    }
    return false;
  }
  walk(root);
  return acc;
}

function clampPoint(point: { node: Node; offset: number }): number {
  const max =
    point.node.nodeType === Node.TEXT_NODE
      ? (point.node.textContent || '').length
      : point.node.childNodes.length;
  return Math.max(0, Math.min(point.offset, max));
}

function textLength(): number {
  const el = elRef.value;
  return el ? collect(el).length : 0;
}

function caretOffset(): number {
  const el = elRef.value;
  if (!el) return 0;
  const sel = document.getSelection();
  if (!sel || !sel.rangeCount) return textLength();
  const range = sel.getRangeAt(0);
  if (!el.contains(range.startContainer)) return textLength();
  return offsetOfPoint(el, range.startContainer, range.startOffset);
}

// 高度固定后插入点可能落在可视区外：主动把光标滚进框内，
// 避免粘贴长文本或采纳建议后光标看不见。无焦点或量不到矩形时不做任何事
function keepCaretVisible() {
  const el = elRef.value;
  if (!el || document.activeElement !== el) return;
  const sel = document.getSelection();
  if (!sel || !sel.rangeCount) return;
  const range = sel.getRangeAt(0).cloneRange();
  // jsdom 等无布局环境没有 Range 的矩形 API，量不到就放弃（不影响编辑）
  if (typeof range.getBoundingClientRect !== 'function') return;
  const rect = range.getBoundingClientRect();
  const box = el.getBoundingClientRect();
  if (!rect.height && !rect.width) return;
  const margin = 4;
  if (rect.bottom > box.bottom - margin) {
    el.scrollTop += rect.bottom - box.bottom + margin;
  } else if (rect.top < box.top + margin) {
    el.scrollTop -= box.top - rect.top + margin;
  }
}

function setCaretRange(start: number, end: number = start) {
  const el = elRef.value;
  if (!el) return;
  const s = locatePoint(el, start);
  const e = locatePoint(el, end);
  const range = document.createRange();
  try {
    range.setStart(s.node, clampPoint(s));
    range.setEnd(e.node, clampPoint(e));
  } catch {
    return;
  }
  const sel = document.getSelection();
  if (!sel) return;
  sel.removeAllRanges();
  sel.addRange(range);
  keepCaretVisible();
}

function selectNode(node: Node) {
  const range = document.createRange();
  range.selectNode(node);
  const sel = document.getSelection();
  if (!sel) return;
  sel.removeAllRanges();
  sel.addRange(range);
}

function insertText(text: string) {
  const el = elRef.value;
  if (!el) return;
  const sel = document.getSelection();
  const inEditor =
    !!sel && sel.rangeCount > 0 && el.contains(sel.getRangeAt(0).commonAncestorContainer);
  if (!inEditor) {
    el.appendChild(document.createTextNode(text));
    setCaretRange(textLength());
    return;
  }
  const range = sel!.getRangeAt(0);
  range.deleteContents();
  const node = document.createTextNode(text);
  range.insertNode(node);
  range.setStartAfter(node);
  range.collapse(true);
  sel!.removeAllRanges();
  sel!.addRange(range);
  keepCaretVisible();
}

function normalizeIfNeeded() {
  const el = elRef.value;
  if (!el) return;
  let dirty = false;
  el.childNodes.forEach(child => {
    if (child.nodeType === Node.TEXT_NODE) return;
    if (isChip(child)) return;
    dirty = true;
  });
  if (!dirty) return;
  const offset = caretOffset();
  const text = collect(el);
  render(text);
  setCaretRange(Math.min(offset, text.length));
}

function commit() {
  const el = elRef.value;
  if (!el) return;
  normalizeIfNeeded();
  const text = collect(el);
  isEmpty.value = text.length === 0;
  emit('update:modelValue', text);
  emit('input');
}

function onInput() {
  // 组词期间 DOM 里是拼音/候选，不能提交（同 textarea 的 composing 守卫）。
  // 占位提示在 compositionstart 时已经收起，这里继续保持，避免拼音画在提示后面。
  if (composing) return;
  commit();
}

function onCompositionStart() {
  composing = true;
  isEmpty.value = false;
}

function onCompositionEnd() {
  composing = false;
  commit();
}

function onBlur() {
  if (composing) {
    composing = false;
    commit();
    return;
  }
  normalizeIfNeeded();
}

function onPaste(e: ClipboardEvent) {
  // 剪贴板里带文件（截图、复制的图片或普通文件）：交回父组件走附件流程，
  // 否则粘贴文件/图片会被这里当纯文本吞掉
  const items = Array.from(e.clipboardData?.items || []);
  const files = Array.from(e.clipboardData?.files || []);
  if (items.some(item => item.kind === 'file') || files.length > 0) {
    emit('paste', e);
    return;
  }
  e.preventDefault();
  const text = e.clipboardData?.getData('text/plain') ?? '';
  if (!text) return;
  insertText(text.replace(/\r\n?/g, '\n'));
  commit();
}

function adjacentChip(dir: -1 | 1): HTMLElement | null {
  const el = elRef.value;
  const sel = document.getSelection();
  if (!el || !sel || !sel.rangeCount) return null;
  const range = sel.getRangeAt(0);
  if (!range.collapsed) return null;

  const node = dir === -1 ? range.startContainer : range.endContainer;
  const offset = dir === -1 ? range.startOffset : range.endOffset;

  if (node.nodeType === Node.TEXT_NODE) {
    const text = node.textContent || '';
    if (dir === -1 && offset > 0) return null;
    if (dir === 1 && offset < text.length) return null;
    let sibling: Node | null = dir === -1 ? node.previousSibling : node.nextSibling;
    while (sibling && sibling.nodeType === Node.TEXT_NODE && !(sibling.textContent || '')) {
      sibling = dir === -1 ? sibling.previousSibling : sibling.nextSibling;
    }
    return isChip(sibling) ? sibling : null;
  }
  if (node === el) {
    const kids = Array.from(el.childNodes);
    let idx = dir === -1 ? offset - 1 : offset;
    while (
      idx >= 0 &&
      idx < kids.length &&
      kids[idx].nodeType === Node.TEXT_NODE &&
      !(kids[idx].textContent || '')
    ) {
      idx += dir;
    }
    const target = kids[idx];
    return isChip(target) ? target : null;
  }
  return null;
}

function deleteSelectedChip(): boolean {
  const el = elRef.value;
  const sel = document.getSelection();
  if (!el || !sel || !sel.rangeCount) return false;
  const range = sel.getRangeAt(0);
  if (range.collapsed) return false;
  if (
    range.startContainer !== el ||
    range.endContainer !== el ||
    range.endOffset !== range.startOffset + 1
  ) {
    return false;
  }
  const target = el.childNodes[range.startOffset];
  if (!isChip(target)) return false;
  const idx = range.startOffset;
  target.remove();
  const nextRange = document.createRange();
  nextRange.setStart(el, Math.max(0, Math.min(idx, el.childNodes.length)));
  nextRange.collapse(true);
  sel.removeAllRanges();
  sel.addRange(nextRange);
  commit();
  return true;
}

function deleteAdjacentChip(dir: -1 | 1): boolean {
  const chip = adjacentChip(dir);
  const el = elRef.value;
  if (!chip || !el) return false;
  const index = Array.prototype.indexOf.call(el.childNodes, chip);
  chip.remove();
  const range = document.createRange();
  range.setStart(el, Math.max(0, Math.min(index, el.childNodes.length)));
  range.collapse(true);
  const sel = document.getSelection();
  if (sel) {
    sel.removeAllRanges();
    sel.addRange(range);
  }
  commit();
  return true;
}

function onKeydown(e: KeyboardEvent) {
  // 组词中的 Enter/方向键属于输入法：必须在派发给父组件前拦截，避免误触发发送或补全导航
  const isComposing = composing || e.isComposing || e.keyCode === 229;
  if (isComposing) return;

  emit('keydown', e);
  // 父组件接管按键时（如 Enter 发送清空 v-model、Tab/Enter 补全替换、方向键导航），
  // Vue 尚未把新 modelValue 刷回 DOM，此时绝不能再调 commit()，否则会把 DOM 里的
  // 旧内容重新回写到 modelValue，导致发送后输入框仍保留原文或补全被回滚
  if (e.defaultPrevented) return;

  if (e.key === 'Enter') {
    e.preventDefault();
    if (e.shiftKey) {
      insertText('\n');
      commit();
    } else {
      emit('submit');
    }
    return;
  }
  if (e.key === 'Backspace' && (deleteSelectedChip() || deleteAdjacentChip(-1))) {
    e.preventDefault();
    return;
  }
  if (e.key === 'Delete' && (deleteSelectedChip() || deleteAdjacentChip(1))) {
    e.preventDefault();
  }
}

function onMouseDown(e: MouseEvent) {
  const target = e.target as HTMLElement | null;
  const chip = target?.closest?.(`.${CHIP_CLASS}`) as HTMLElement | null;
  if (!chip) return;
  e.preventDefault();
  elRef.value?.focus();
  selectNode(chip);
}

watch(
  () => props.modelValue,
  value => {
    const el = elRef.value;
    if (!el) return;
    if (collect(el) === value) return;
    if (composing) return;
    render(value || '');
  },
  { flush: 'sync' },
);

watch(
  [() => props.skillIds, () => props.commandIds],
  () => {
    const el = elRef.value;
    if (!el || composing) return;
    const text = collect(el);
    if (!text.includes('/')) return;
    const currentRefs = Array.from(el.querySelectorAll(`.${CHIP_CLASS}`)).map(n => {
      const chip = n as HTMLElement;
      const kind = chip.classList.contains(`${CHIP_CLASS}-command`)
        ? 'command'
        : chip.classList.contains(`${CHIP_CLASS}-skill`)
          ? 'skill'
          : chip.classList.contains(`${CHIP_CLASS}-session`)
            ? 'session'
            : 'file';
      return `${kind}:${chip.dataset.cref || ''}`;
    });
    const nextRefs = splitRefSegments(text, props.skillIds, props.commandIds)
      .filter((s): s is Extract<typeof s, { kind: 'ref' }> => s.kind === 'ref')
      .map(s => `${s.refKind}:${s.text}`);
    if (
      currentRefs.length === nextRefs.length &&
      currentRefs.every((v, i) => v === nextRefs[i])
    ) {
      return;
    }
    const focused = document.activeElement === el;
    const offset = focused ? caretOffset() : 0;
    render(text);
    if (focused) setCaretRange(Math.min(offset, text.length));
  },
);

onMounted(() => render(props.modelValue || ''));

const control = {
  get value() {
    const el = elRef.value;
    return el ? collect(el) : '';
  },
  get selectionStart() {
    return caretOffset();
  },
  setSelectionRange(start: number, end?: number) {
    setCaretRange(start, end ?? start);
  },
  focus() {
    elRef.value?.focus();
  },
};

defineExpose({ el: elRef, control, insertText, focus: () => elRef.value?.focus() });
</script>

<!-- 非 scoped：胶囊是运行期 createElement 出来的，没有 scoped 的 data-v 标记，
     scoped 样式对其无效。类名统一 ce- 前缀避免污染 -->
<style>
.ce-input {
  min-height: 46px;
  /* 与 min-height 同值：高度固定，内容超出在框内滚动，不随输入增高 */
  height: 46px;
  max-height: 100%;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-gutter: stable;
  outline: none;
  white-space: pre-wrap;
  overflow-wrap: break-word;
  word-break: normal;
  color: var(--text);
  caret-color: var(--text);
  cursor: text;
  font: inherit;
  line-height: inherit;
}
.ce-input::-webkit-scrollbar {
  width: 8px;
  height: 8px;
}
.ce-input::-webkit-scrollbar-track {
  background: transparent;
}
.ce-input::-webkit-scrollbar-thumb {
  border-radius: 999px;
  background: color-mix(in srgb, var(--text) 20%, transparent);
}
.ce-input::-webkit-scrollbar-thumb:hover {
  background: color-mix(in srgb, var(--text) 34%, transparent);
}
.ce-input.is-empty::before {
  content: attr(data-placeholder);
  color: var(--text-faint);
  pointer-events: none;
}
/* @ 引用胶囊：带图标的小标签，语义上是「不可分割的一个词」 */
.ce-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 260px;
  padding: 0 7px 0 5px;
  margin: 0 1px;
  border-radius: 6px;
  border: 1px solid color-mix(in srgb, var(--accent) 26%, transparent);
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 0.94em;
  line-height: 1.45;
  vertical-align: middle;
  white-space: nowrap;
  overflow: hidden;
  cursor: default;
}
.ce-chip-session,
.ce-chip-skill,
.ce-chip-command {
  border-color: color-mix(in srgb, var(--accent) 26%, transparent);
  background: var(--accent-soft);
  color: var(--accent);
}
.ce-chip-file {
  border-color: color-mix(in srgb, var(--accent2) 30%, transparent);
  background: color-mix(in srgb, var(--accent2) 15%, transparent);
  color: var(--accent2);
}
.ce-chip-icon {
  display: inline-flex;
  flex-shrink: 0;
}
.ce-chip-icon svg {
  width: 11px;
  height: 11px;
  overflow: visible;
}
.ce-chip-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>