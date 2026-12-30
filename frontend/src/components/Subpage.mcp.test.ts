import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';

import Subpage from './Subpage.vue';
import { useAppStore } from '../stores/appStore';

function mountMcp() {
  (window as any).pywebview = { api: {} };
  return mount(Subpage, {
    props: { visible: true, subType: 'mcp' },
    global: { stubs: { teleport: true } },
  });
}

const TAVILY = {
  id: 'tavily',
  title: 'Tavily 搜索',
  description: '实时网页搜索',
  quota_note: '月送 1000 积分',
  api_key_required: true,
  api_key_label: 'Tavily API Key',
  api_key_hint: '到 Tavily 官网注册后复制 API Key',
  signup_url: 'https://app.tavily.com/home',
};

const TOKENRHYTHM = {
  id: 'tokenrhythm',
  title: '基元律动工具（网页搜索 / 网页抓取）',
  description: '基元律动 Web Search 与 Web Fetch',
  quota_note: '按次计费',
  api_key_required: true,
  auto_key: true,
  api_key_label: '基元律动 API Key',
  api_key_hint: '已登录基元律动账号时自动使用模型配置里绑定的 API Key',
  signup_url: 'https://tokenrhythm.studio/account/keys',
};

describe('Subpage - 内置 MCP 服务', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  afterEach(() => {
    delete (window as any).pywebview;
  });

  it('展示内置服务，免 Key 的服务点击启用直接提交', async () => {
    const store = useAppStore();
    store.mcpBuiltins = [
      {
        id: 'exa',
        title: 'Exa 搜索',
        description: '海外网页搜索与正文抓取',
        quota_note: '免 Key 可试用',
        api_key_required: false,
        api_key_label: 'Exa API Key（可选）',
        api_key_hint: '免 Key 即可直接启用',
        signup_url: 'https://dashboard.exa.ai/api-keys',
      },
    ];
    const enable = vi.fn(async () => {});
    (store as any).enableMcpBuiltin = enable;
    const wrapper = mountMcp();

    expect(wrapper.get('[data-test="mcp-builtin-exa"]').text()).toContain('Exa 搜索');
    expect(wrapper.get('[data-test="mcp-builtin-default-off"]').text()).toContain('默认关闭');
    await wrapper.get('[data-test="mcp-builtin-enable-exa"]').trigger('click');

    expect(enable).toHaveBeenCalledWith('exa');
    expect(wrapper.find('[data-test="mcp-key-dialog"]').exists()).toBe(false);
  });

  it('需要 API Key 的服务弹出填写 Key 对话框，填写后提交', async () => {
    const store = useAppStore();
    store.mcpBuiltins = [TAVILY];
    const enable = vi.fn(async () => ({ ok: true }));
    (store as any).enableMcpBuiltin = enable;
    const openUrl = vi.fn(async () => true);
    (store as any).openExternalUrl = openUrl;
    const wrapper = mountMcp();

    await wrapper.get('[data-test="mcp-builtin-enable-tavily"]').trigger('click');
    expect(enable).not.toHaveBeenCalled();

    const dialog = wrapper.get('[data-test="mcp-key-dialog"]');
    expect(dialog.text()).toContain('Tavily 搜索');
    expect(dialog.text()).toContain('Tavily 官网注册');
    await wrapper.get('[data-test="mcp-key-dialog-signup"]').trigger('click');
    expect(openUrl).toHaveBeenCalledWith('https://app.tavily.com/home');

    await wrapper.get('[data-test="mcp-key-dialog-input"]').setValue('tvly-abc');
    await wrapper.get('[data-test="mcp-key-dialog-confirm"]').trigger('click');
    await flushPromises();

    expect(enable).toHaveBeenCalledWith('tavily', 'tvly-abc');
    expect(wrapper.find('[data-test="mcp-key-dialog"]').exists()).toBe(false);
  });

  it('已连接的内置服务显示已启用，不再展示启用按钮', () => {
    const store = useAppStore();
    store.mcpBuiltins = [
      {
        id: 'yuanbao',
        title: '腾讯元宝搜索',
        description: '',
        quota_note: '',
        api_key_required: true,
        api_key_label: 'KEY',
        api_key_hint: '',
        signup_url: '',
      },
    ];
    store.mcps = [{ name: 'yuanbao', enabled: true, connected: true, tools_count: 1 }];
    const wrapper = mountMcp();

    expect(wrapper.get('[data-test="mcp-builtin-yuanbao"]').text()).toContain('已启用');
    expect(wrapper.find('[data-test="mcp-builtin-enable-yuanbao"]').exists()).toBe(false);
  });

  it('自动取 Key 的服务：模型配置无可用 Key 时弹出对话框并展示原因', async () => {
    const store = useAppStore();
    store.mcpBuiltins = [TOKENRHYTHM];
    const enable = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, need_key: true, msg: '未找到可用的 API Key，请填写 API Key' })
      .mockResolvedValueOnce({ ok: true, msg: '正在启用' });
    (store as any).enableMcpBuiltin = enable;
    const wrapper = mountMcp();

    await wrapper.get('[data-test="mcp-builtin-enable-tokenrhythm"]').trigger('click');
    await flushPromises();

    expect(enable).toHaveBeenNthCalledWith(1, 'tokenrhythm');
    const dialog = wrapper.get('[data-test="mcp-key-dialog"]');
    expect(wrapper.get('[data-test="mcp-key-dialog-msg"]').text()).toContain('未找到可用的 API Key');
    expect(dialog.text()).toContain('已登录基元律动账号');

    await wrapper.get('[data-test="mcp-key-dialog-input"]').setValue('sk-tr');
    await wrapper.get('[data-test="mcp-key-dialog-confirm"]').trigger('click');
    await flushPromises();

    expect(enable).toHaveBeenNthCalledWith(2, 'tokenrhythm', 'sk-tr');
    expect(wrapper.find('[data-test="mcp-key-dialog"]').exists()).toBe(false);
  });

  it('提交的 Key 校验失败时保留对话框并展示原因', async () => {
    const store = useAppStore();
    store.mcpBuiltins = [TOKENRHYTHM];
    const enable = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, need_key: true, msg: '未找到可用的 API Key，请填写 API Key' })
      .mockResolvedValueOnce({
        ok: false,
        need_key: true,
        msg: 'API Key 无法使用（已失效或无权限），请重新填写',
      });
    (store as any).enableMcpBuiltin = enable;
    const wrapper = mountMcp();

    await wrapper.get('[data-test="mcp-builtin-enable-tokenrhythm"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="mcp-key-dialog-input"]').setValue('sk-bad');
    await wrapper.get('[data-test="mcp-key-dialog-confirm"]').trigger('click');
    await flushPromises();

    expect(enable).toHaveBeenNthCalledWith(2, 'tokenrhythm', 'sk-bad');
    expect(wrapper.find('[data-test="mcp-key-dialog"]').exists()).toBe(true);
    expect(wrapper.get('[data-test="mcp-key-dialog-msg"]').text()).toContain('无法使用');
  });

  it('空 Key 不提交，取消按钮关闭对话框', async () => {
    const store = useAppStore();
    store.mcpBuiltins = [TAVILY];
    const enable = vi.fn(async () => ({ ok: true }));
    (store as any).enableMcpBuiltin = enable;
    const wrapper = mountMcp();

    await wrapper.get('[data-test="mcp-builtin-enable-tavily"]').trigger('click');
    await wrapper.get('[data-test="mcp-key-dialog-confirm"]').trigger('click');
    expect(enable).not.toHaveBeenCalled();
    expect(wrapper.get('[data-test="mcp-key-dialog-msg"]').text()).toContain('请先填写 API Key');

    await wrapper.get('[data-test="mcp-key-dialog-cancel"]').trigger('click');
    expect(wrapper.find('[data-test="mcp-key-dialog"]').exists()).toBe(false);
  });
});
