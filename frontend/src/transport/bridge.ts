import { callDesktopHost, isDesktopShell, isHostWindowMethod } from './desktopHost';
import { callRpc, capabilities, clientTrust, wsConnected } from './wsClient';
import type { RpcOptions } from './types';

function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = String(reader.result || '');
      const comma = dataUrl.indexOf(',');
      resolve(comma >= 0 ? dataUrl.slice(comma + 1) : dataUrl);
    };
    reader.onerror = () => reject(reader.error || new Error('文件读取失败'));
    reader.readAsDataURL(file);
  });
}

export const bridge = {
  isDesktopShell,
  wsConnected,
  clientTrust,
  capabilities,

  call(method: string, args: unknown[] = [], opts?: RpcOptions): Promise<unknown> {
    if (isHostWindowMethod(method)) {
      return callDesktopHost(method, args);
    }
    return callRpc(method, args, opts);
  },

  async uploadFile(file: File): Promise<{ ok: boolean; path?: string; msg?: string }> {
    const b64 = await fileToBase64(file);
    const res = await callRpc('upload_file', [file.name, b64]);
    return (res as { ok: boolean; path?: string; msg?: string }) || { ok: false, msg: '上传失败' };
  },
};
