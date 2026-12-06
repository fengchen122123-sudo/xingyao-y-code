import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';

import { useAppStore } from './appStore';


beforeEach(() => setActivePinia(createPinia()));

afterEach(() => {
  (window as any).pywebview = undefined;
  vi.restoreAllMocks();
});

it('openFilePreview 收到图片响应时按 image 类型填充 dataUrl', async () => {
  const readFilePreview = vi.fn().mockResolvedValue({
    ok: true,
    kind: 'image',
    data_url: 'data:image/png;base64,iVBORw0KGgo=',
    path: 'D:\\proj\\pic.png',
  });
  (window as any).pywebview = { api: { read_file_preview: readFilePreview } };
  const store = useAppStore();

  await store.openFilePreview('D:\\proj\\pic.png');

  expect(store.filePreview.show).toBe(true);
  expect(store.filePreview.kind).toBe('image');
  expect(store.filePreview.dataUrl).toBe('data:image/png;base64,iVBORw0KGgo=');
  expect(store.filePreview.loading).toBe(false);
});

it('openFilePreview 收到文本响应时 kind 为 text 且无 dataUrl', async () => {
  const readFilePreview = vi.fn().mockResolvedValue({
    ok: true,
    content: 'hello',
    truncated: false,
    path: 'D:\\proj\\foo.md',
  });
  (window as any).pywebview = { api: { read_file_preview: readFilePreview } };
  const store = useAppStore();

  await store.openFilePreview('D:\\proj\\foo.md');

  expect(store.filePreview.show).toBe(true);
  expect(store.filePreview.kind).toBe('text');
  expect(store.filePreview.dataUrl).toBe('');
  expect(store.filePreview.content).toBe('hello');
});

it('closeFilePreview 清空 dataUrl 释放 base64 内存', async () => {
  const readFilePreview = vi.fn().mockResolvedValue({
    ok: true,
    kind: 'image',
    data_url: 'data:image/png;base64,iVBORw0KGgo=',
    path: 'D:\\proj\\pic.png',
  });
  (window as any).pywebview = { api: { read_file_preview: readFilePreview } };
  const store = useAppStore();

  await store.openFilePreview('D:\\proj\\pic.png');
  store.closeFilePreview();

  expect(store.filePreview.show).toBe(false);
  expect(store.filePreview.dataUrl).toBe('');
});

it('openFilePreview 支持 audio / video / archive / table 类型填充', async () => {
  const store = useAppStore();

  (window as any).pywebview = {
    api: {
      read_file_preview: vi.fn().mockResolvedValue({
        ok: true,
        kind: 'archive',
        format: 'zip',
        total_entries: 2,
        total_files: 2,
        total_dirs: 0,
        total_uncompressed: 120,
        entries: [{ name: 'a.py', is_dir: false, size: 120 }],
      }),
    },
  };
  await store.openFilePreview('D:\\proj\\bundle.zip');
  expect(store.filePreview.kind).toBe('archive');
  expect(store.filePreview.archiveEntries).toHaveLength(1);
  expect(store.filePreview.archiveStats?.totalFiles).toBe(2);

  (window as any).pywebview = {
    api: {
      read_file_preview: vi.fn().mockResolvedValue({
        ok: true,
        kind: 'table',
        format: 'xlsx',
        sheets: [{ name: 'Sheet1', rows: [['A', 'B'], ['1', '2']], total_rows: 2, total_cols: 2 }],
      }),
    },
  };
  await store.openFilePreview('D:\\proj\\data.xlsx');
  expect(store.filePreview.kind).toBe('table');
  expect(store.filePreview.tableSheets?.[0].rows).toEqual([['A', 'B'], ['1', '2']]);

  (window as any).pywebview = {
    api: {
      read_file_preview: vi.fn().mockResolvedValue({
        ok: true,
        kind: 'video',
        data_url: 'data:video/mp4;base64,AAA',
        size: 1024,
      }),
    },
  };
  await store.openFilePreview('D:\\proj\\clip.mp4');
  expect(store.filePreview.kind).toBe('video');
  expect(store.filePreview.dataUrl).toBe('data:video/mp4;base64,AAA');
});
