const EXT_ICONS: Record<string, string> = {
  py: '🐍', pyc: '🐍', pyw: '🐍',
  js: '🟨', mjs: '🟨', cjs: '🟨',
  ts: '🟦', mts: '🟦', cts: '🟦',
  jsx: '⚛️', tsx: '⚛️',
  vue: '💚', v: '🔷',
  html: '🟧', htm: '🟧', css: '🎨', scss: '🎨', less: '🎨',
  java: '☕', class: '☕', jar: '☕',
  c: '🔵', h: '🔵', cpp: '🔵', cc: '🔵', hpp: '🔵',
  cs: '🟪', go: '🔹', rs: '🦀', php: '🐘', rb: '💎', swift: '🧡',
  kt: '🟣', lua: '🌙', r: '📈',
  txt: '📄', log: '📄', md: '📝', pdf: '📕',
  doc: '📘', docx: '📘',
  xls: '📗', xlsx: '📗', csv: '📊',
  ppt: '📙', pptx: '📙',
  json: '🧾', yaml: '🧾', yml: '🧾', toml: '🧾', ini: '🧾', cfg: '🧾',
  xml: '🧾', sql: '🗄️', db: '🗄️', sqlite: '🗄️',
  zip: '📦', rar: '📦', '7z': '📦', tar: '📦', gz: '📦', bz2: '📦', xz: '📦',
  png: '🖼️', jpg: '🖼️', jpeg: '🖼️', gif: '🖼️', bmp: '🖼️', ico: '🖼️',
  svg: '🖼️', webp: '🖼️', mp3: '🎵', wav: '🎵', flac: '🎵',
  mp4: '🎬', mkv: '🎬', avi: '🎬', mov: '🎬',
  exe: '⚙️', dll: '🧩', so: '🧩', lib: '🧩', ocx: '🧩',
  bat: '🖥️', cmd: '🖥️', ps1: '🖥️', sh: '🐚', bash: '🐚', zsh: '🐚',
};

export function fileExt(name: string): string {
  const idx = name.lastIndexOf('.');
  return idx > 0 ? name.slice(idx + 1).toLowerCase() : '';
}

export function extIcon(name: string): string {
  return EXT_ICONS[fileExt(name)] ?? '📄';
}

import type { IconName } from '../components/iconPaths';

export type FileCategory =
  | 'script'
  | 'code'
  | 'pdf'
  | 'doc'
  | 'sheet'
  | 'slide'
  | 'data'
  | 'archive'
  | 'image'
  | 'audio'
  | 'video'
  | 'file';

export interface FileBadgeVisual {
  category: FileCategory;
  icon: IconName;
  extLabel: string;
}

const SCRIPT_EXTS = new Set(['bat', 'cmd', 'ps1', 'sh', 'bash', 'zsh', 'fish']);
const CODE_EXTS = new Set([
  'py', 'pyc', 'pyw', 'js', 'mjs', 'cjs', 'ts', 'mts', 'cts', 'jsx', 'tsx',
  'vue', 'svelte', 'html', 'htm', 'css', 'scss', 'less', 'java', 'kt', 'c',
  'h', 'cpp', 'cc', 'hpp', 'cs', 'go', 'rs', 'php', 'rb', 'swift', 'lua', 'r',
]);
const DOC_EXTS = new Set(['doc', 'docx', 'rtf', 'odt', 'md', 'markdown', 'txt', 'log']);
const SHEET_EXTS = new Set(['xls', 'xlsx', 'csv', 'tsv', 'ods']);
const SLIDE_EXTS = new Set(['ppt', 'pptx', 'key', 'odp']);
const DATA_EXTS = new Set(['json', 'yaml', 'yml', 'toml', 'ini', 'cfg', 'xml', 'sql', 'db', 'sqlite', 'env']);
const ARCHIVE_EXTS = new Set(['zip', 'rar', '7z', 'tar', 'gz', 'bz2', 'xz', 'tgz']);
const IMAGE_EXTS = new Set(['png', 'jpg', 'jpeg', 'gif', 'bmp', 'ico', 'svg', 'webp', 'avif']);
const AUDIO_EXTS = new Set(['mp3', 'wav', 'flac', 'aac', 'ogg', 'm4a']);
const VIDEO_EXTS = new Set(['mp4', 'mkv', 'avi', 'mov', 'webm', 'm4v']);

export function fileBadgeVisual(nameOrExt: string, explicitExt?: string): FileBadgeVisual {
  const ext = (explicitExt ? explicitExt.replace(/^\./, '').toLowerCase() : fileExt(nameOrExt));
  const extLabel = (ext || 'file').toUpperCase();
  if (SCRIPT_EXTS.has(ext)) return { category: 'script', icon: 'square-terminal', extLabel };
  if (CODE_EXTS.has(ext)) return { category: 'code', icon: 'file-code', extLabel };
  if (ext === 'pdf') return { category: 'pdf', icon: 'file-text', extLabel };
  if (DOC_EXTS.has(ext)) return { category: 'doc', icon: 'file-text', extLabel };
  if (SHEET_EXTS.has(ext)) return { category: 'sheet', icon: 'file-spreadsheet', extLabel };
  if (SLIDE_EXTS.has(ext)) return { category: 'slide', icon: 'layers', extLabel };
  if (DATA_EXTS.has(ext)) return { category: 'data', icon: 'file-code', extLabel };
  if (ARCHIVE_EXTS.has(ext)) return { category: 'archive', icon: 'file-archive', extLabel };
  if (IMAGE_EXTS.has(ext)) return { category: 'image', icon: 'image', extLabel };
  if (AUDIO_EXTS.has(ext)) return { category: 'audio', icon: 'music', extLabel };
  if (VIDEO_EXTS.has(ext)) return { category: 'video', icon: 'film', extLabel };
  return { category: 'file', icon: 'file', extLabel };
}

export function formatFileSize(bytes: number | null | undefined): string {
  if (bytes == null || isNaN(bytes)) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(2)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
}
