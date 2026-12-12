import { readFileSync } from 'node:fs';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';

import SettingsPage from './SettingsPage.vue';
import { DISCLAIMER_CLAUSES, DISCLAIMER_VERSION } from '../data/disclaimer';
import { useAppStore } from '../stores/appStore';


describe('SettingsPage', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    const store = useAppStore();
    store.$patch({
      modelProtocols: [
        { id: 'anthropic', label: 'Anthropic Messages (/v1/messages)', path: '/v1/messages' },
        { id: 'openai', label: 'Chat Completions (/chat/completions)', path: '/chat/completions' },
        { id: 'responses', label: 'Responses (/responses)', path: '/responses' },
      ],
      modelPresets: [
        {
          id: 'deepseek',
          name: '深度求索',
          base_url: 'https://api.deepseek.com',
          protocol: 'responses',
          models: [
            { name: 'deepseek-v4-pro', context_window: 1000000, supports_vision: false },
          ],
        },
      ],
      providers: [
        {
          id: 'p1',
          name: '测试厂商',
          base_url: 'https://api.example.com',
          protocol: 'responses',
          has_api_key: true,
          models: [
            {
              id: 'm1',
              name: 'model-one',
              provider_id: 'p1',
              provider_name: '测试厂商',
              context_window: 200000,
              supports_vision: true,
              supports_function_calling: false,
              computer_protocol: '',
            },
          ],
        },
      ],
    });
  });

  it('shows preset providers and only asks for an API key', async () => {
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="add-provider-toggle"]').trigger('click');
    await wrapper.get('[data-test="preset-deepseek"]').trigger('click');

    expect(wrapper.find('[data-test="preset-api-key"]').exists()).toBe(true);
    expect(wrapper.text()).toContain('Responses (/responses)');
    expect(wrapper.find('[data-test="custom-name"]').exists()).toBe(false);
  });

  it('shows configured providers first and expands add-provider choices on demand', async () => {
    const wrapper = mount(SettingsPage);

    expect(wrapper.find('[data-test="provider-p1"]').exists()).toBe(true);
    expect(wrapper.find('[data-test="preset-deepseek"]').exists()).toBe(false);

    await wrapper.get('[data-test="add-provider-toggle"]').trigger('click');

    const orderedActions = wrapper.findAll('[data-test]').map(item => item.attributes('data-test'));
    expect(orderedActions.indexOf('provider-p1')).toBeLessThan(orderedActions.indexOf('add-provider-toggle'));
    expect(orderedActions.indexOf('add-provider-toggle')).toBeLessThan(orderedActions.indexOf('preset-deepseek'));
    expect(orderedActions.indexOf('preset-deepseek')).toBeLessThan(orderedActions.indexOf('add-custom-provider'));
  });

  it('switches from model configuration to token statistics', async () => {
    const store = useAppStore();
    vi.spyOn(store, 'loadTokenStatistics').mockResolvedValue(null);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="token-statistics-nav"]').trigger('click');

    expect(wrapper.find('.model-settings-card').exists()).toBe(false);
    expect(wrapper.find('[data-test="token-statistics-page"]').exists()).toBe(true);
  });

  it('switches to the legacy token statistics view', async () => {
    const store = useAppStore();
    vi.spyOn(store, 'loadTokenStatistics').mockResolvedValue(null);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="token-statistics-legacy-nav"]').trigger('click');

    expect(wrapper.find('[data-test="token-statistics-page-legacy"]').exists()).toBe(true);
    expect(wrapper.find('[data-test="token-statistics-page"]').exists()).toBe(false);
  });

  it('opens the GUI appearance page from settings navigation', async () => {
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="appearance-nav"]').trigger('click');

    expect(wrapper.get('[data-test="gui-theme-settings"]').isVisible()).toBe(true);
  });

  it('opens the extensible system settings page from settings navigation', async () => {
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="system-settings-nav"]').trigger('click');

    expect(wrapper.get('[data-test="system-settings-page"]').isVisible()).toBe(true);
  });

  it('opens the hooks page from settings navigation and refreshes the list', async () => {
    const store = useAppStore();
    const refreshSpy = vi.spyOn(store, 'refreshHooks').mockResolvedValue(undefined);
    const wrapper = mount(SettingsPage);

    expect(wrapper.find('[data-test="hook-new-btn"]').exists()).toBe(false);
    expect(refreshSpy).not.toHaveBeenCalled();

    await wrapper.get('[data-test="hooks-nav"]').trigger('click');

    expect(wrapper.text()).toContain('钩子 Hooks');
    expect(wrapper.get('[data-test="hook-new-btn"]').isVisible()).toBe(true);
    expect(refreshSpy).toHaveBeenCalledTimes(1);
  });

  it('opens a model editor with the multimodal choice', async () => {
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    await wrapper.get('[data-test="add-model"]').trigger('click');

    expect(wrapper.get('[data-test="model-modal"]').isVisible()).toBe(true);
    expect(wrapper.get('[data-test="model-supports-vision"]').attributes('type')).toBe('checkbox');
    expect(wrapper.text()).toContain('是否支持多模态');
  });

  it('opens a model editor with function calling and computer protocol fields', async () => {
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    await wrapper.get('[data-test="add-model"]').trigger('click');

    expect(wrapper.get('[data-test="model-supports-function-calling"]').attributes('type')).toBe('checkbox');
    const protocol = wrapper.get<HTMLSelectElement>('[data-test="model-computer-protocol"]');
    expect(protocol.element.value).toBe('');
    const optionValues = Array.from(protocol.element.options).map(option => option.value);
    expect(optionValues).toEqual(['', 'none', 'generic', 'native_openai']);
    expect(wrapper.text()).toContain('自动');
  });

  it('defaults legacy models to the auto protocol in the editor', async () => {
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    const editButton = wrapper.findAll('.configured-model-row .row-actions button')
      .find(button => button.text() === '编辑');
    expect(editButton).toBeDefined();
    await editButton!.trigger('click');

    expect(wrapper.get<HTMLInputElement>('[data-test="model-supports-vision"]').element.checked).toBe(true);
    expect(wrapper.get<HTMLInputElement>('[data-test="model-supports-function-calling"]').element.checked).toBe(false);
    expect(wrapper.get<HTMLSelectElement>('[data-test="model-computer-protocol"]').element.value).toBe('');
  });

  it('saves a new model with the auto protocol as an empty string', async () => {
    const store = useAppStore();
    const addModel = vi.spyOn(store, 'addModel').mockResolvedValue({ ok: true } as never);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    await wrapper.get('[data-test="add-model"]').trigger('click');
    await wrapper.get('[data-test="model-modal"] input[placeholder="模型 ID"]').setValue('model-auto');
    await wrapper.get('[data-test="model-supports-vision"]').setValue(true);
    await wrapper.get('[data-test="model-supports-function-calling"]').setValue(true);
    await wrapper.get('[data-test="model-modal"]').trigger('submit');

    expect(addModel).toHaveBeenCalledWith('p1', 'model-auto', 128000, true, true, '', 0, null);
  });

  it('blocks saving generic protocol without vision and function calling', async () => {
    const store = useAppStore();
    const addModel = vi.spyOn(store, 'addModel').mockResolvedValue({ ok: true } as never);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="add-model"]').trigger('click');
    await wrapper.get('[data-test="model-modal"] input[placeholder="模型 ID"]').setValue('bad-generic');
    await wrapper.get('[data-test="model-computer-protocol"]').setValue('generic');

    expect(wrapper.get('[data-test="model-computer-protocol-error"]').text()).toBe(
      'computer_protocol=generic 要求声明 supports_vision，且 supports_function_calling 未被显式关闭',
    );
    await wrapper.get('[data-test="model-modal"]').trigger('submit');

    expect(addModel).not.toHaveBeenCalled();
    expect(wrapper.find('[data-test="model-modal"]').exists()).toBe(true);
  });

  it('saves a generic model with vision and function calling enabled', async () => {
    const store = useAppStore();
    const addModel = vi.spyOn(store, 'addModel').mockResolvedValue({ ok: true } as never);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="add-model"]').trigger('click');
    await wrapper.get('[data-test="model-modal"] input[placeholder="模型 ID"]').setValue('vision-model');
    await wrapper.get('[data-test="model-supports-vision"]').setValue(true);
    await wrapper.get('[data-test="model-supports-function-calling"]').setValue(true);
    await wrapper.get('[data-test="model-computer-protocol"]').setValue('generic');

    expect(wrapper.find('[data-test="model-computer-protocol-error"]').exists()).toBe(false);
    await wrapper.get('[data-test="model-modal"]').trigger('submit');

    expect(addModel).toHaveBeenCalledWith('p1', 'vision-model', 128000, true, true, 'generic', 0, null);
    expect(wrapper.find('[data-test="model-modal"]').exists()).toBe(false);
  });

  it('keeps the model editor open when the backdrop is clicked', async () => {
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="add-model"]').trigger('click');
    await wrapper.get('.modal-mask').trigger('click');

    expect(wrapper.find('[data-test="model-modal"]').exists()).toBe(true);
  });

  it.each([
    ['close', '.modal-head button'],
    ['cancel', '.modal-actions .secondary-button'],
  ])('closes the model editor through the %s action', async (_action, selector) => {
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="add-model"]').trigger('click');
    await wrapper.get(selector).trigger('click');

    expect(wrapper.find('[data-test="model-modal"]').exists()).toBe(false);
  });

  it('手动新增 Gemini 模型时使用后端规格并保留用户指定的窗口', async () => {
    const store = useAppStore();
    store.modelDefaults = {
      'gemini-4-neon': { context_window: 1048576, supports_vision: true },
    };
    const wrapper = mount(SettingsPage);
    await wrapper.get('[data-test="add-model"]').trigger('click');
    const name = wrapper.get('[data-test="model-modal"] input[placeholder="模型 ID"]');
    const context = wrapper.get<HTMLInputElement>('[data-test="model-modal"] input[type="number"]');
    await name.setValue('gemini-4-neon');
    expect(context.element.value).toBe('1048576');
    expect(wrapper.get<HTMLInputElement>('[data-test="model-supports-vision"]').element.checked).toBe(true);
    await context.setValue(250000);
    await name.setValue('gemini/gemini-4-neon');
    expect(context.element.value).toBe('250000');
  });

  it('closes the model editor after saving succeeds', async () => {
    const store = useAppStore();
    vi.spyOn(store, 'addModel').mockResolvedValue({ ok: true } as never);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="add-model"]').trigger('click');
    await wrapper.get('[data-test="model-modal"] input[placeholder="模型 ID"]').setValue('saved-model');
    await wrapper.get('[data-test="model-modal"]').trigger('submit');

    expect(wrapper.find('[data-test="model-modal"]').exists()).toBe(false);
  });

  it('selects the first configured provider when the backend snapshot arrives after mount', async () => {
    const store = useAppStore();
    const presets = JSON.parse(JSON.stringify(store.modelPresets));
    const providers = JSON.parse(JSON.stringify(store.providers));
    store.modelPresets = [];
    store.providers = [];
    const wrapper = mount(SettingsPage);

    store.modelPresets = presets;
    store.providers = providers;
    await wrapper.vm.$nextTick();

    expect(wrapper.find('[data-test="provider-p1"].active').exists()).toBe(true);
    expect(wrapper.find('[data-test="preset-api-key"]').exists()).toBe(false);
  });

  it('keeps the model editor open when saving fails', async () => {
    const store = useAppStore();
    vi.spyOn(store, 'addModel').mockResolvedValue(null);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    await wrapper.get('[data-test="add-model"]').trigger('click');
    await wrapper.get('[data-test="model-modal"] input[placeholder="模型 ID"]').setValue('broken-model');
    await wrapper.get('[data-test="model-modal"]').trigger('submit');

    expect(wrapper.find('[data-test="model-modal"]').exists()).toBe(true);
  });

  it('renders no reasoning controls and sends null for the reasoning choice', async () => {
    // 思考设置已从编辑弹窗下线：弹窗里不该有任何思考相关控件；
    // 提交时一律传 null（后端语义 = 不落键），避免改上下文窗口这类无关操作覆盖既有档位。
    // fixed 模型（始终开启思考）后端一律拒绝写入，若前端把回填的 "on" 传出去，
    // 用户只改上下文窗口也会收到"思考设置未生效"的虚假警告。
    const store = useAppStore();
    const updateSpy = vi.spyOn(store, 'updateModel').mockResolvedValue({ ok: true } as never);
    store.$patch({
      providers: [
        {
          id: 'p1',
          name: '测试厂商',
          base_url: 'https://api.example.com',
          protocol: 'responses',
          has_api_key: true,
          models: [
            {
              id: 'm1',
              name: 'kimi-k2.7-code',
              provider_id: 'p1',
              provider_name: '测试厂商',
              context_window: 200000,
              supports_vision: true,
              supports_function_calling: true,
              computer_protocol: '',
              reasoning_choice: 'on',
              reasoning_options: [],
              reasoning_visible: true,
              reasoning_kind: 'fixed',
              reasoning_disabled_reason: '该模型始终开启思考',
            },
          ],
        },
      ],
    });
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    const editButton = wrapper.findAll('.configured-model-row .row-actions button')
      .find(button => button.text() === '编辑');
    await editButton!.trigger('click');
    await wrapper.get('[data-test="model-modal"]').trigger('submit');
    await flushPromises();

    expect(wrapper.findAll('[data-test^="model-reasoning"]').length).toBe(0);

    expect(updateSpy).toHaveBeenCalledTimes(1);
    expect(updateSpy.mock.calls[0]![8]).toBeNull();
  });

  it('keeps a stored reasoning level untouched when saving an unrelated edit', async () => {
    const store = useAppStore();
    const updateSpy = vi.spyOn(store, 'updateModel').mockResolvedValue({ ok: true } as never);
    store.$patch({
      providers: [
        {
          id: 'p1',
          name: '测试厂商',
          base_url: 'https://api.example.com',
          protocol: 'responses',
          has_api_key: true,
          models: [
            {
              id: 'm1',
              name: 'deepseek-v4-pro',
              provider_id: 'p1',
              provider_name: '测试厂商',
              context_window: 200000,
              supports_vision: true,
              supports_function_calling: true,
              computer_protocol: '',
              reasoning_choice: 'default',
              reasoning_options: [
                { value: 'default', label: '默认' },
                { value: 'off', label: '关闭' },
                { value: 'high', label: '高' },
                { value: 'max', label: '最高' },
              ],
              reasoning_visible: true,
              reasoning_kind: 'effort',
              reasoning_disabled_reason: '',
            },
          ],
        },
      ],
    });
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    const editButton = wrapper.findAll('.configured-model-row .row-actions button')
      .find(button => button.text() === '编辑');
    await editButton!.trigger('click');
    // 编辑弹窗不再管理思考设置：弹窗里没有相关控件，保存时第 9 个参数必须传 null，
    // 由后端保留用户已存的档位，而不是被弹窗里的默认值覆盖。
    expect(wrapper.findAll('[data-test^="model-reasoning"]').length).toBe(0);

    await wrapper.get('[data-test="model-modal"]').trigger('submit');
    await flushPromises();

    expect(updateSpy).toHaveBeenCalledTimes(1);
    const args = updateSpy.mock.calls[0];
    expect(args.length).toBe(9);
    expect(args[args.length - 1]).toBeNull();
  });

  it('does not probe reasoning capabilities while typing a model name', async () => {
    const store = useAppStore();
    const probeSpy = vi.spyOn(store, 'getReasoningSnapshotByName').mockResolvedValue(null);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    await wrapper.get('[data-test="add-model"]').trigger('click');
    await wrapper.get('[data-test="model-modal"] input[placeholder="模型 ID"]').setValue('deepseek-v4-pro');
    await new Promise(resolve => setTimeout(resolve, 450));
    await flushPromises();

    expect(probeSpy).not.toHaveBeenCalled();
  });

  it('reveals the configured API key when clicking 显示', async () => {
    const store = useAppStore();
    const spy = vi.spyOn(store, 'getProviderApiKey').mockResolvedValue('sk-real-key');
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    const textarea = wrapper.get('[data-test="provider-api-key"]');
    expect(textarea.attributes('type')).toBeUndefined();
    expect(textarea.classes()).toContain('key-masked');

    await wrapper.get('[data-test="toggle-provider-key"]').trigger('click');
    await flushPromises();

    expect(spy).toHaveBeenCalledWith('p1');
    expect((textarea.element as HTMLTextAreaElement).value).toBe('sk-real-key');
    expect(textarea.classes()).not.toContain('key-masked');

    await wrapper.get('[data-test="toggle-provider-key"]').trigger('click');
    await flushPromises();
    expect(textarea.classes()).toContain('key-masked');
  });

  it('does not reveal when the key cannot be loaded', async () => {
    const store = useAppStore();
    vi.spyOn(store, 'getProviderApiKey').mockResolvedValue(null);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    await wrapper.get('[data-test="toggle-provider-key"]').trigger('click');
    await flushPromises();

    expect(wrapper.get('[data-test="provider-api-key"]').classes()).toContain('key-masked');
  });

  it('adds and removes a command permission rule', async () => {
    const add = vi.fn(async () => ({ ok: true, status: 'added' }));
    const remove = vi.fn(async () => ({ ok: true, status: 'removed' }));
    (window as any).pywebview = {
      api: {
        get_permission_rules: vi.fn(async () => ({
          ok: true,
          commands: ['git status'],
          write_files: [],
          edit_files: [],
        })),
        add_permission_rule: add,
        remove_permission_rule: remove,
      },
    };
    const store = useAppStore();
    vi.spyOn(store, 'askConfirm').mockResolvedValue(true);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="permission-nav"]').trigger('click');
    await flushPromises();
    await wrapper.get('[data-test="add-permission-rule"]').trigger('click');
    await wrapper.get('[data-test="permission-rule-type"]').setValue('command');
    await wrapper.get('[data-test="permission-rule-value"]').setValue('git diff');
    await wrapper.get('[data-test="save-permission-rule"]').trigger('click');

    expect(add).toHaveBeenCalledWith('command', 'git diff');

    await wrapper.get('[data-test="remove-permission-command-0"]').trigger('click');
    expect(remove).toHaveBeenCalledWith('command', 'git status');
  });

  it('copies the API key through the copy button', async () => {
    const store = useAppStore();
    vi.spyOn(store, 'getProviderApiKey').mockResolvedValue('sk-real-key');
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    await wrapper.get('[data-test="copy-provider-key"]').trigger('click');
    await flushPromises();

    expect(writeText).toHaveBeenCalledWith('sk-real-key');
    expect(wrapper.get('[data-test="provider-api-key"]').classes()).toContain('key-masked');
  });

  it('saves a multi-line API key as-is through updateProvider', async () => {
    const store = useAppStore();
    const updateSpy = vi.spyOn(store, 'updateProvider').mockResolvedValue({ ok: true } as never);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    const textarea = wrapper.get('[data-test="provider-api-key"]');
    expect(textarea.element.tagName).toBe('TEXTAREA');
    await textarea.setValue('k1\nk2');
    await textarea.trigger('input');

    const saveButton = wrapper.findAll('button').find(button => button.text() === '保存厂商配置');
    expect(saveButton).toBeDefined();
    await saveButton!.trigger('click');
    await flushPromises();

    expect(updateSpy).toHaveBeenCalledTimes(1);
    expect(updateSpy).toHaveBeenCalledWith('p1', '测试厂商', 'https://api.example.com', 'k1\nk2', 'responses');
  });

  it('accepts a multi-line API key for preset providers', async () => {
    const store = useAppStore();
    const addSpy = vi.spyOn(store, 'addPresetProvider').mockResolvedValue({ ok: true, provider_id: 'p1' } as never);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="add-provider-toggle"]').trigger('click');
    await wrapper.get('[data-test="preset-deepseek"]').trigger('click');

    const textarea = wrapper.get('[data-test="preset-api-key"]');
    expect(textarea.element.tagName).toBe('TEXTAREA');
    await textarea.setValue('k1\nk2');
    await textarea.trigger('input');

    const saveButton = wrapper.findAll('button').find(button => button.text() === '保存并添加厂商');
    expect(saveButton).toBeDefined();
    await saveButton!.trigger('click');
    await flushPromises();

    expect(addSpy).toHaveBeenCalledTimes(1);
    expect(addSpy).toHaveBeenCalledWith('deepseek', 'k1\nk2');
  });

  it('accepts a multi-line API key for custom providers', async () => {
    const store = useAppStore();
    const addSpy = vi.spyOn(store, 'addProvider').mockResolvedValue({ ok: true, provider_id: 'p1' } as never);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="add-provider-toggle"]').trigger('click');
    await wrapper.get('[data-test="add-custom-provider"]').trigger('click');

    await wrapper.get('[data-test="custom-name"]').setValue('团队网关');
    await wrapper.get('[data-test="custom-base-url"]').setValue('https://gw.example.com/v1');
    const textarea = wrapper.get('[data-test="custom-api-key"]');
    expect(textarea.element.tagName).toBe('TEXTAREA');
    await textarea.setValue('k1\nk2');
    await textarea.trigger('input');

    const addButton = wrapper.findAll('button.primary-button').find(button => button.text() === '添加厂商');
    expect(addButton).toBeDefined();
    await addButton!.trigger('click');
    await flushPromises();

    expect(addSpy).toHaveBeenCalledTimes(1);
    expect(addSpy).toHaveBeenCalledWith('团队网关', 'https://gw.example.com/v1', 'k1\nk2', 'openai');
  });

  it('renders the disclaimer document with all clauses intact', async () => {
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="disclaimer-nav"]').trigger('click');

    expect(wrapper.get('.settings-header h1').text()).toBe('免责条款');
    const doc = wrapper.get('[data-test="disclaimer-doc"]');
    expect(wrapper.findAll('.disclaimer-clause').length).toBe(DISCLAIMER_CLAUSES.length);
    expect(DISCLAIMER_CLAUSES.length).toBe(10);
    expect(wrapper.get('[data-test="disclaimer-version"]').text()).toBe(DISCLAIMER_VERSION);
    expect(DISCLAIMER_VERSION).toBe('v1.1');
    const expectedKeyCount = DISCLAIMER_CLAUSES.filter((c) => c.key).length;
    expect(wrapper.findAll('[data-test="disclaimer-key-tag"]').length).toBe(expectedKeyCount);
    // 关键法定免责边界与 v1.1 新增条款必须存在，防止后续编辑误删
    const text = doc.text();
    expect(text).toContain('不提供、不运营任何生成式人工智能模型服务');
    expect(text).toContain('官方快捷登录');
    expect(text).toContain('远程访问、第三方扩展与自动化风险');
    expect(text).toContain('高风险关键系统');
    expect(text).toContain('责任限制');
    expect(text).toContain('法律允许的最大范围内');
    expect(text).toContain('按「现状」提供');
    expect(text).toContain('适用中华人民共和国法律');
  });

  it('displays the micro error banner (Option B) when model test fails and allows copying/dismissing', async () => {
    const store = useAppStore();
    const rawError = 'litellm.AuthenticationError: AuthenticationError: OpenAIException - Invalid Authentication';
    vi.spyOn(store, 'testModel').mockResolvedValue({ ok: false, msg: rawError } as never);
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, { clipboard: { writeText } });
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    const testBtn = wrapper.findAll('.row-actions button').find(b => b.text().includes('测试'));
    expect(testBtn).toBeDefined();
    await testBtn!.trigger('click');
    await flushPromises();

    const banner = wrapper.find('[data-test="model-error-banner"]');
    expect(banner.exists()).toBe(true);
    expect(banner.text()).toContain('API Key 无效或未授权');
    expect(banner.text()).toContain('请检查该厂商配置的 API Key');

    await wrapper.get('[data-test="copy-test-error"]').trigger('click');
    expect(writeText).toHaveBeenCalledWith(rawError);

    await wrapper.get('[data-test="dismiss-test-error"]').trigger('click');
    expect(wrapper.find('[data-test="model-error-banner"]').exists()).toBe(false);
  });

  it('displays inline success indicator when model test succeeds without error banner', async () => {
    const store = useAppStore();
    vi.spyOn(store, 'testModel').mockResolvedValue({ ok: true, msg: '连接成功' } as never);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    const testBtn = wrapper.findAll('.row-actions button').find(b => b.text().includes('测试'));
    await testBtn!.trigger('click');
    await flushPromises();

    expect(wrapper.find('[data-test="model-error-banner"]').exists()).toBe(false);
    expect(wrapper.find('.test-result.ok').exists()).toBe(true);
    expect(wrapper.get('.test-result.ok').text()).toContain('连接成功');
  });

  it('keeps the back-workspace button pinned outside the scrollable nav list', async () => {
    const store = useAppStore();
    const closeSpy = vi.spyOn(store, 'closeModelSettings').mockImplementation(() => {});
    const wrapper = mount(SettingsPage);

    const navTop = wrapper.get('.settings-nav > .settings-nav-top');
    const navScroll = wrapper.get('.settings-nav > [data-test="settings-nav-scroll"]');
    const backBtn = navTop.get('[data-test="back-workspace-btn"]');

    expect(backBtn.text()).toContain('返回工作区');
    expect(navScroll.find('[data-test="back-workspace-btn"]').exists()).toBe(false);
    expect(navScroll.find('[data-test="system-settings-nav"]').exists()).toBe(true);
    expect(navScroll.find('[data-test="disclaimer-nav"]').exists()).toBe(true);
    expect(navScroll.find('.settings-user').exists()).toBe(true);

    await backBtn.trigger('click');
    await flushPromises();
    expect(closeSpy).toHaveBeenCalledTimes(1);

    const source = readFileSync('src/components/SettingsPage.vue', 'utf-8');
    const css = source.slice(source.indexOf('<style'));
    expect(css).toMatch(/\.settings-nav\s*{[^}]*overflow:\s*hidden;/);
    expect(css).toMatch(/\.settings-nav-top\s*{[^}]*flex-shrink:\s*0;/);
    expect(css).toMatch(/\.settings-nav-scroll\s*{[^}]*flex:\s*1;[^}]*min-height:\s*0;[^}]*overflow-y:\s*auto;/);
    expect(css).toMatch(/\.settings-page--mobile \.settings-nav-scroll\s*{[^}]*flex-direction:\s*row;[^}]*overflow-x:\s*auto;[^}]*overflow-y:\s*hidden;/);
  });

  it('厂商模型清单改用可搜索下拉，选中后回填模型 ID 与上下文窗口', async () => {
    const store = useAppStore();
    vi.spyOn(store, 'fetchProviderModels').mockResolvedValue({
      ok: true,
      models: [
        { id: 'glm-5.3', model_type: '文本', context_window: 1000000 },
        { id: 'kimi-k3', model_type: '多模态', context_window: 256000 },
      ],
    } as never);
    const wrapper = mount(SettingsPage);

    await wrapper.get('[data-test="provider-p1"]').trigger('click');
    await wrapper.get('[data-test="add-model"]').trigger('click');
    await wrapper.get('[data-test="fetch-models"]').trigger('click');
    await flushPromises();

    // 43+ 条候选不再交给原生 select（其弹出层无法限高），而是可搜索下拉
    const trigger = wrapper.get('[data-test="remote-model-select"]');
    expect(trigger.text()).toContain('共 2 个模型，点选自动填充');

    await trigger.trigger('click');
    const items = wrapper.findAll('.ss-item');
    expect(items).toHaveLength(2);
    await items[1].trigger('mousedown');

    const modelIdInput = wrapper.get('[data-test="model-modal"] input.mono');
    expect((modelIdInput.element as HTMLInputElement).value).toBe('kimi-k3');
    const contextInput = wrapper.findAll('[data-test="model-modal"] input[type="number"]')[0];
    expect((contextInput.element as HTMLInputElement).value).toBe('256000');
    expect(wrapper.find('.ss-panel').exists()).toBe(false);
  });
});
