import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useAppStore } from './appStore';

describe('appStore 远程剪贴板降级与账号状态同步', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('saveClipboardImage 遇 method not allowed 时自动回退 upload_file', async () => {
    const uploadFile = vi.fn().mockResolvedValue({ ok: true, path: 'C:/tmp/paste.png' });
    (window as any).pywebview = {
      api: {
        save_clipboard_image: vi.fn().mockRejectedValue(new Error('method not allowed')),
        upload_file: uploadFile,
      },
    };
    const store = useAppStore();

    const path = await store.saveClipboardImage('data:image/png;base64,QUJD');

    expect(path).toBe('C:/tmp/paste.png');
    expect(uploadFile).toHaveBeenCalledWith('paste.png', 'QUJD');
  });

  it('tr_auth_changed 事件在登录与退出时同步更新 trAuth、弹窗/浮层及模型列表', () => {
    const store = useAppStore();
    const applySettings = vi.spyOn(store, 'applyModelSettings').mockImplementation(() => {});
    store.trLoginModal.show = true;

    const fakeSettings = {
      providers: [{ id: 'p1', name: '基元律动' }],
      models: [{ id: 'm1', name: 'deepseek', provider_id: 'p1' }],
    };

    store.handleBridgeEvent({
      type: 'tr_auth_changed',
      data: {
        logged_in: true,
        configured: true,
        user: { id: 7, nickname: '木偶' },
        settings: fakeSettings,
      },
    });

    expect(store.trAuth.status).toBe('loggedIn');
    expect(store.trAuth.user).toEqual({ id: 7, nickname: '木偶' });
    expect(store.trAuth.configured).toBe(true);
    expect(store.trLoginModal.show).toBe(false);
    expect(applySettings).toHaveBeenCalledWith(fakeSettings);

    store.trOverview.data = { ok: true };
    store.trOverview.error = 'old';
    store.trAccountPanel.show = true;

    store.handleBridgeEvent({
      type: 'tr_auth_changed',
      data: {
        logged_in: false,
        configured: false,
        user: null,
        settings: { providers: [], models: [] },
      },
    });

    expect(store.trAuth.status).toBe('anonymous');
    expect(store.trAuth.user).toBeNull();
    expect(store.trAuth.configured).toBe(false);
    expect(store.trOverview.data).toBeNull();
    expect(store.trOverview.error).toBe('');
    expect(store.trAccountPanel.show).toBe(false);
    expect(applySettings).toHaveBeenCalledWith({ providers: [], models: [] });
  });
});
