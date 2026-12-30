import { computed, ref, onUnmounted } from 'vue';
import { useAppStore } from '../stores/appStore';
import { fileExt } from '../utils/fileIcon';
import type { AttachmentItem } from '../types/composer';
import { isDesktopShell } from '../transport/desktopHost';

export type { AttachmentItem } from '../types/composer';

const IMAGE_EXTS = new Set(['png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp', 'avif']);
function isImagePath(p: string): boolean { return IMAGE_EXTS.has(fileExt(p)); }

// ------------------------------------------------------------------
// 拖拽路径的等待者注册表（模块级，两个输入区共用）：
// Python 侧 dom.on('drop') 收到完整路径后通过 window.__ycode_on_drop_paths 推送，
// 前端按文件名集合匹配等待中的 drop，避免连续拖拽串单。
// ------------------------------------------------------------------
interface DropWaiter {
  names: string[];
  keys: string[];
  timer: number;
  resolve: (paths: string[]) => void;
}
const dropWaiters: DropWaiter[] = [];
let dropPushBound = false;

function sameNames(a: string[], b: string[]): boolean {
  if (a.length !== b.length) return false;
  const sa = [...a].sort();
  const sb = [...b].sort();
  return sa.every((v, i) => v === sb[i]);
}

function ensureDropPushBound() {
  if (dropPushBound || typeof window === 'undefined') return;
  dropPushBound = true;
  (window as unknown as { __ycode_on_drop_paths?: (p: unknown) => void }).__ycode_on_drop_paths =
    (payload: unknown) => {
      const files = (payload as { files?: { name?: string; path?: string }[] })?.files || [];
      const valid = files.filter(f => f && f.path);
      if (!valid.length) return;
      const names = valid.map(f => String(f.name || ''));
      // M28 修复：从尾部向前找"最新"的同名等待者（同名文件跨目录连续拖拽时，
      // 路径到达顺序与拖拽顺序一致，最新等待者才是本次拖拽）；
      // 超时的等待者已被其 timer 自行摘除，数组中存在的即未超时
      let idx = -1;
      for (let i = dropWaiters.length - 1; i >= 0; i--) {
        if (sameNames(dropWaiters[i].names, names)) { idx = i; break; }
      }
      // 名字对不上时（如拖拽被部分过滤）仅在唯一等待者时才兜底，
      // 多等待者场景下盲目兜底最早等待者会错配串单
      if (idx < 0 && dropWaiters.length === 1) idx = 0;
      if (idx < 0) return;
      const waiter = dropWaiters.splice(idx, 1)[0];
      clearTimeout(waiter.timer);
      waiter.resolve(valid.map(f => String(f.path)));
    };
}

function waitDroppedPaths(names: string[], timeoutMs: number, keys: string[] = []): Promise<string[]> {
  ensureDropPushBound();
  return new Promise(resolve => {
    const waiter: DropWaiter = {
      names,
      keys: [...keys],
      resolve,
      timer: window.setTimeout(() => {
        const i = dropWaiters.indexOf(waiter);
        if (i >= 0) dropWaiters.splice(i, 1);
        resolve([]);
      }, timeoutMs),
    };
    dropWaiters.push(waiter);
  });
}

function cancelWaiterForRemovedChip(path: string) {
  for (let i = dropWaiters.length - 1; i >= 0; i--) {
    const w = dropWaiters[i];
    const ki = w.keys.indexOf(path);
    if (ki < 0) continue;
    w.keys.splice(ki, 1);
    if (!w.keys.length) {
      dropWaiters.splice(i, 1);
      clearTimeout(w.timer);
      w.resolve([]);
    }
    return;
  }
}

export function useAttachments() {
  const store = useAppStore();
  function currentAttachments(): AttachmentItem[] {
    const runtime = store._getSessionRuntime();
    if (!runtime.composerAttachments) runtime.composerAttachments = [];
    return runtime.composerAttachments;
  }
  const attachments = computed<AttachmentItem[]>({
    get: currentAttachments,
    set: value => { store._getSessionRuntime().composerAttachments = value; },
  });
  const dragging = ref(false);
  let dragDepth = 0;
  let boundEl: HTMLElement | null = null;

  function baseName(p: string): string {
    const idx = Math.max(p.lastIndexOf('\\'), p.lastIndexOf('/'));
    return idx >= 0 ? p.slice(idx + 1) : p;
  }

  async function pickAttachments() {
    const target = currentAttachments();
    const paths = await store.pickFiles();
    if (!paths.length) return;
    await addPaths(paths, target);
  }

  const UPLOAD_MAX_BYTES = 50 * 1024 * 1024;

  function fileToDataB64(file: File): Promise<string> {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const dataUrl = String(reader.result || '');
        resolve(dataUrl.slice(dataUrl.indexOf(',') + 1));
      };
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(file);
    });
  }

  async function uploadFiles(files: File[], target = currentAttachments()) {
    const validFiles: File[] = [];
    for (const file of files) {
      if (file.size > UPLOAD_MAX_BYTES) {
        store.notifyChat(`「${file.name}」超过 50MB，无法上传`);
        continue;
      }
      validFiles.push(file);
    }
    if (!validFiles.length) return;

    const pendingPairs: Array<{ file: File; key: string }> = validFiles.map((file, idx) => {
      const key = `__upload__${Date.now()}_${idx}_${file.name}`;
      target.push({
        path: key,
        name: file.name,
        ext: fileExt(file.name),
        size: typeof file.size === 'number' ? file.size : null,
        loading: true,
      });
      return { file, key };
    });

    const removeKey = (key: string) => {
      const idx = target.findIndex(a => a.path === key);
      if (idx >= 0) target.splice(idx, 1);
    };

    const uploadedPaths: string[] = [];
    for (const { file, key } of pendingPairs) {
      // 用户在上传前主动移除了占位芯片，跳过该文件
      if (!target.some(a => a.path === key)) continue;
      try {
        const b64 = await fileToDataB64(file);
        const path = await store.uploadFile(file.name, b64);
        const stillKept = target.some(a => a.path === key);
        removeKey(key);
        if (path && stillKept) uploadedPaths.push(path);
      } catch {
        removeKey(key);
        store.notifyChat(`「${file.name}」上传失败，请重试`);
      }
    }
    if (uploadedPaths.length) await addPaths(uploadedPaths, target);
  }

  async function addPaths(paths: string[], target = currentAttachments()) {
    let infos: AttachmentItem[] = [];
    try {
      infos = await store.getFilesInfo(paths);
    } catch {
      // 后端不可用时退化为仅展示文件名，不影响发送
      infos = [];
    }
    const byPath = new Map(infos.map(i => [i.path, i]));
    for (const p of paths) {
      if (target.some(a => a.path === p)) continue;
      const info = byPath.get(p);
      const name = info?.name || baseName(p);
      target.push({
        path: p,
        name,
        ext: info?.ext ?? fileExt(name),
        size: info?.size ?? null,
      });
    }
    const imagePaths = paths.filter(isImagePath);
    if (imagePaths.length) {
      try {
        const thumbs = await store.fetchAttachmentThumbnails(imagePaths);
        if (thumbs.size) {
          for (const a of target) {
            if (!a.thumb && thumbs.has(a.path)) a.thumb = thumbs.get(a.path);
          }
        }
      } catch { }
    }
  }
  function handlePaste(e: ClipboardEvent) {
    const items = e.clipboardData?.items;
    const images: File[] = [];
    const otherFiles: File[] = [];
    if (items) {
      for (const item of Array.from(items)) {
        if (item.kind !== 'file') continue;
        const f = item.getAsFile();
        if (!f) continue;
        if (item.type.startsWith('image/') || f.type.startsWith('image/')) {
          images.push(f);
        } else {
          otherFiles.push(f);
        }
      }
    }
    if (!images.length && !otherFiles.length && e.clipboardData?.files) {
      for (const f of Array.from(e.clipboardData.files)) {
        if (f.type.startsWith('image/')) images.push(f);
        else otherFiles.push(f);
      }
    }
    const target = currentAttachments();
    if (!images.length && !otherFiles.length) {
      const plainText = typeof e.clipboardData?.getData === 'function'
        ? e.clipboardData.getData('text/plain')
        : '';
      if (!plainText) {
        void (async () => {
          const clip = await store.getClipboardFiles();
          if (clip.paths.length) {
            await addPaths(clip.paths, target);
            if (clip.skippedDirs > 0) {
              store.notifyChat('已忽略文件夹，仅支持粘贴文件');
            }
          } else if (clip.skippedDirs > 0) {
            store.notifyChat('暂不支持直接粘贴文件夹，请粘贴文件或使用 @ 引用');
          }
        })();
      }
      return;
    }
    e.preventDefault();
    void (async () => {
      // 桌面端优先读系统剪贴板 CF_HDROP：直接拿到本地真实路径（支持多文件、零拷贝、保留原文件名）；
      // 截图位图或远程浏览器粘贴时 CF_HDROP 为空，无缝回退到 saveClipboardImage / uploadFiles。
      const clip = await store.getClipboardFiles();
      if (clip.paths.length) {
        await addPaths(clip.paths, target);
        if (clip.skippedDirs > 0) {
          store.notifyChat('已忽略文件夹，仅支持粘贴文件');
        }
        return;
      }
      for (const file of images) {
        const reader = new FileReader();
        reader.onload = async () => {
          const dataUrl = String(reader.result || '');
          if (!dataUrl) return;
          const path = await store.saveClipboardImage(dataUrl);
          if (path) await addPaths([path], target);
        };
        reader.readAsDataURL(file);
      }
      if (otherFiles.length) {
        await uploadFiles(otherFiles, target);
      }
    })();
  }

  function removeAttachment(path: string) {
    const target = currentAttachments();
    const index = target.findIndex(a => a.path === path);
    if (index >= 0) target.splice(index, 1);
    // M29 修复：删除拖拽占位 chip 时同步取消对应等待者，
    // 否则 4s 等待结束后路径到达会把已删除的附件复活
    cancelWaiterForRemovedChip(path);
  }

  function clearAttachments(target = currentAttachments()) {
    target.splice(0, target.length);
  }

  function openAttachmentImage(path: string) {
    const urls = currentAttachments().map(a => a.thumb).filter((u): u is string => !!u);
    if (!urls.length) return;
    const target = currentAttachments();
    const idx = target.filter(a => a.thumb).findIndex(a => a.path === path);
    store.openLightbox(urls, Math.max(0, idx));
  }
  // ------------------------------------------------------------------
  // 拖拽文件到输入框：复用 pywebview 的 DOM drop 桥拿到完整本地路径
  // ------------------------------------------------------------------
  function onDragOver(e: DragEvent) {
    if (!e.dataTransfer) return;
    e.dataTransfer.dropEffect = 'copy';
    e.preventDefault();
  }

  function onDragEnter(e: DragEvent) {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    dragDepth += 1;
    dragging.value = true;
  }

  function onDragLeave(e: DragEvent) {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) dragging.value = false;
  }

  async function onDrop(e: DragEvent) {
    e.preventDefault();
    dragDepth = 0;
    dragging.value = false;
    const files = e.dataTransfer?.files;
    if (!files || !files.length) return;
    const target = currentAttachments();

    // 1) 立即上屏：pywebviewFullPath 只注入到 Python 侧事件，JS 的 File 对象
    //    拿不到路径，但文件名/大小可同步读取——先渲染 loading 占位 chip
    const dropped = Array.from(files).filter(f => f.name);
    if (!dropped.length) return;
    const pendingKeys: string[] = [];
    dropped.forEach((f, idx) => {
      const key = `__pending__${Date.now()}_${idx}_${f.name}`;
      pendingKeys.push(key);
      target.push({
        path: key,
        name: f.name,
        ext: fileExt(f.name),
        size: typeof f.size === 'number' ? f.size : null,
        loading: true,
      });
    });
    const removePending = () => {
      for (let i = target.length - 1; i >= 0; i--) {
        if (pendingKeys.includes(target[i].path)) target.splice(i, 1);
      }
    };

    const isBrowserTransport =
      typeof window !== 'undefined' &&
      Boolean((window as any).__ycTransportActive) &&
      !isDesktopShell.value;
    if (store.isRemoteBridgeClient() || isBrowserTransport) {
      try {
        await uploadFiles(dropped, target);
      } finally {
        removePending();
      }
      return;
    }

    // 2) 等待 Python 侧 dom.on('drop') 推送完整路径（事件驱动，替代原先的
    //    "Python 存储 + 前端轮询"——那个方案有竞态：首次拖拽读不到、
    //    连续拖拽读到上一次的旧路径）
    let paths = await waitDroppedPaths(dropped.map(f => f.name), 4000, pendingKeys);

    if (!target.some(a => pendingKeys.includes(a.path))) {
      removePending();
      return;
    }

    // 3) 推送超时：兜底轮询一次旧桥接（兼容尚未升级的 Python 侧），再退化为
    //    text/uri-list 解析
    // 旧桥接只有一个全局槽位，无法区分并发拖拽。仍有其他 waiter 时禁止消费，
    // 否则先超时的会话可能拿走另一会话的路径并写入错误草稿。
    if (!paths.length && dropWaiters.length === 0) {
      const api = window.pywebview?.api;
      if (api?.report_dropped_files) {
        try {
          const res = await api.report_dropped_files({});
          paths = ((res && res.paths) || []).filter((p: string) => !!p);
        } catch {
          // 桥接失败继续走 uri-list 兜底
        }
      }
    }
    if (!paths.length) {
      const uriList = e.dataTransfer?.getData('text/uri-list') || '';
      paths = uriList
        .split('\n')
        .map(s => s.trim())
        .filter(s => s.startsWith('file:///'))
        .map(s => decodeURIComponent(s.replace('file:///', '')));
    }

    const removedNames = new Set(
      pendingKeys
        .filter(k => !target.some(a => a.path === k))
        .map(k => k.replace(/^__pending__\d+_\d+_/, '')),
    );
    removePending();
    paths = paths.filter(p => !removedNames.has(baseName(p)));
    if (paths.length) {
      await addPaths(paths, target);
      return;
    }
    // 路径推送超时/缺失（如页面刷新后 pywebview 挂在 body 上的拖放监听丢失、
    // 旧桥接无记录）时兜底：直接读取拖入 File 的内容上传落盘，仍把附件加到
    // 输入框；上传失败由 uploadFiles 逐文件提示。
    const remainingFiles = dropped.filter(f => !removedNames.has(f.name));
    if (remainingFiles.length) await uploadFiles(remainingFiles, target);
  }

  // 必须用原生 addEventListener 注册 drop：pywebview 只拦截原生监听器的 drop 事件，
  // Vue 模板 @drop 不会触发其完整路径注入逻辑
  function bindDrop(el: HTMLElement) {
    boundEl = el;
    el.addEventListener('dragover', onDragOver);
    el.addEventListener('dragenter', onDragEnter);
    el.addEventListener('dragleave', onDragLeave);
    el.addEventListener('drop', onDrop);
  }

  function unbindDrop() {
    if (!boundEl) return;
    boundEl.removeEventListener('dragover', onDragOver);
    boundEl.removeEventListener('dragenter', onDragEnter);
    boundEl.removeEventListener('dragleave', onDragLeave);
    boundEl.removeEventListener('drop', onDrop);
    boundEl = null;
    dragDepth = 0;
    dragging.value = false;
  }

  onUnmounted(unbindDrop);

  return {
    attachments, pickAttachments, removeAttachment, clearAttachments, handlePaste,
    dragging, bindDrop, unbindDrop, addPaths, uploadFiles, openAttachmentImage,
  };
}
