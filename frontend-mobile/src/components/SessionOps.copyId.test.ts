import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { nextTick } from 'vue';
import SessionOps from './SessionOps.vue';
import { useAppStore, type SessionItem } from '../stores/app';

const UUID = '11111111-2222-4333-8444-555555555555';

function target(overrides: Partial<SessionItem> = {}): SessionItem {
  return {
    name: 'conv-1',
    display_name: '修复登录',
    count: 3,
    workdir: 'GLOBAL',
    is_global: true,
    updated_at: '',
    ...overrides,
  };
}

function mountOps(item: SessionItem) {
  const pinia = createPinia();
  setActivePinia(pinia);
  useAppStore();
  // 只关心主菜单里的「复制会话 ID」，其余弹层用空桩避免 Vant 组件解析告警
  const passthrough = { template: '<div><slot /></div>' };
  const wrapper = mount(SessionOps, {
    props: { show: true, target: item },
    global: {
      plugins: [pinia],
      stubs: {
        vanPopup: passthrough,
        vanEmpty: true,
      },
    },
  });
  return wrapper;
}

function findCopyItem(wrapper: ReturnType<typeof mountOps>) {
  return wrapper.findAll('.menui').find((n) => n.text().includes('复制会话 ID'));
}

describe('SessionOps 复制会话 ID', () => {
  beforeEach(() => {
    // 安全上下文 + clipboard 可用，走 navigator.clipboard 分支
    Object.defineProperty(window, 'isSecureContext', { value: true, configurable: true });
  });

  it('长按菜单里有「复制会话 ID」项', () => {
    const wrapper = mountOps(target({ session_uuid: UUID }));
    const item = findCopyItem(wrapper);
    expect(item).toBeTruthy();
    expect(item!.text()).toContain('复制会话 ID');
  });

  it('点击后把会话 UUID 写入剪贴板并关闭菜单', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });

    const wrapper = mountOps(target({ session_uuid: UUID }));
    await findCopyItem(wrapper)!.trigger('click');
    await nextTick();
    await new Promise((r) => setTimeout(r, 0));

    expect(writeText).toHaveBeenCalledWith(UUID);
    expect(wrapper.emitted('close')).toBeTruthy();
  });

  it('会话缺少 session_uuid 时不写剪贴板', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });

    const wrapper = mountOps(target({ session_uuid: undefined }));
    await findCopyItem(wrapper)!.trigger('click');
    await new Promise((r) => setTimeout(r, 0));

    expect(writeText).not.toHaveBeenCalled();
  });

  it('非安全上下文（局域网 HTTP）走 execCommand 兜底', async () => {
    Object.defineProperty(window, 'isSecureContext', { value: false, configurable: true });
    const execCommand = vi.fn().mockReturnValue(true);
    Object.defineProperty(document, 'execCommand', { value: execCommand, configurable: true });

    const wrapper = mountOps(target({ session_uuid: UUID }));
    await findCopyItem(wrapper)!.trigger('click');
    await new Promise((r) => setTimeout(r, 0));

    expect(execCommand).toHaveBeenCalledWith('copy');
  });
});
