import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';

import SystemSettings from './SystemSettings.vue';
import { useAppStore } from '../stores/appStore';


const turnStepLimitFields = {
  agent_turn_step_limit: 200,
  agent_turn_step_limit_min: 10,
  agent_turn_step_limit_max: 1000,
};

const contextWatermarkFields = {
  context_watermark_base: null as number | null,
  context_watermark_base_min: 50000,
  context_watermark_base_max: 2000000,
};

const aiOutputDirFields = {
  ai_output_dir: 'C:\\ycode-data\\tmp',
  ai_output_dir_setting: '',
  ai_output_dir_default: 'C:\\ycode-data\\tmp',
};

const computerSettings = {
  subagent_enabled: true,
  browser_control_enabled: false,
  computer_control_enabled: false,
  computer_browser: 'edge',
  computer_browser_options: [
    {
      browser: 'edge', label: 'Microsoft Edge', available: true,
      executable: 'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe', unavailable_reason: '',
    },
    {
      browser: 'chrome', label: 'Google Chrome', available: false,
      executable: '', unavailable_reason: '未安装或不在 星瑶Code 的 PATH 中',
    },
  ],
  computer_profile_path: 'C:\\ycode-data\\browser-profiles\\edge',
  computer_platform_supported: true,
  computer_hotkey_available: true,
  computer_hotkey: 'Ctrl+Alt+Esc',
  computer_active_model_capability: {
    model: 'glm-5.3-flash', eligible: true, protocol: 'generic', error_code: '', reason: '',
  },
  computer_run: {
    run_id: '', owner_session_id: '', owner_turn_id: '', status: 'idle', target: '',
    browser: '', model_name: '', protocol: 'none', started_at: 0, action_count: 0,
    current_action: '', current_surface: '', preview_url: '', pause_reason: '',
    stop_reason: '', error_code: '', hotkey_available: false,
  },
};


describe('SystemSettings', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('renders the selected interpreter in one compact select and disables unavailable options', () => {
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'powershell',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
      command_shell_options: [
        {
          id: 'pwsh', label: 'PowerShell 7+', description: '现代 PowerShell',
          available: false, executable: '', unavailable_reason: '未安装',
        },
        {
          id: 'powershell', label: 'Windows PowerShell 5.1', description: 'Windows 自带',
          available: true, executable: 'powershell.exe', unavailable_reason: '',
        },
      ],
    };

    const wrapper = mount(SystemSettings);

    const select = wrapper.get<HTMLSelectElement>('[data-test="command-shell-select"]');
    const unavailable = wrapper.get('[data-test="shell-pwsh"]');

    expect(select.element.value).toBe('powershell');
    expect(unavailable.attributes('disabled')).toBeDefined();
    expect(unavailable.text()).toContain('未安装');
  });

  it('saves an available interpreter selected by the user', async () => {
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
      command_shell_options: [
        {
          id: 'auto', label: '自动（系统默认）', description: '兼容旧行为',
          available: true, executable: 'cmd.exe', unavailable_reason: '',
        },
        {
          id: 'cmd', label: 'CMD', description: '传统解释器',
          available: true, executable: 'cmd.exe', unavailable_reason: '',
        },
      ],
    };
    const save = vi.spyOn(store, 'setCommandShell').mockResolvedValue(true);
    const wrapper = mount(SystemSettings);

    await wrapper.get<HTMLSelectElement>('[data-test="command-shell-select"]').setValue('cmd');

    expect(save).toHaveBeenCalledWith('cmd');
  });

  it('renders the remote token ttl select and saves the chosen value', async () => {
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
      command_shell_options: [],
    };
    const save = vi.spyOn(store, 'setRemoteTokenTtl').mockResolvedValue(true);
    const wrapper = mount(SystemSettings);

    const select = wrapper.get<HTMLSelectElement>('[data-test="remote-token-ttl-select"]');
    expect(select.element.value).toBe('86400');

    await select.setValue('604800');

    expect(save).toHaveBeenCalledWith(604800);
  });

  it('saves a valid custom turn step limit', async () => {
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
      command_shell_options: [],
    };
    const save = vi.spyOn(store, 'setAgentTurnStepLimit').mockResolvedValue(true);
    const wrapper = mount(SystemSettings);

    await wrapper.get('[data-test="turn-step-limit-input"]').setValue('300');
    await wrapper.get('[data-test="save-turn-step-limit"]').trigger('click');

    expect(save).toHaveBeenCalledWith(300);
  });

  it('does not call the backend for an out-of-range value', async () => {
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
      command_shell_options: [],
    };
    const save = vi.spyOn(store, 'setAgentTurnStepLimit').mockResolvedValue(true);
    const wrapper = mount(SystemSettings);

    await wrapper.get('[data-test="turn-step-limit-input"]').setValue('1001');

    expect(wrapper.get('[data-test="turn-step-limit-error"]').text()).toContain('10–1000');
    expect(wrapper.get('[data-test="save-turn-step-limit"]').attributes('disabled')).toBeDefined();
    expect(save).not.toHaveBeenCalled();
  });

  function mountWithContextWatermark(overrides: Record<string, unknown> = {}) {
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
      command_shell_options: [],
      ...overrides,
    } as typeof store.systemSettings;
    return { store, wrapper: mount(SystemSettings) };
  }

  it('renders the context watermark base row with the bounds from the snapshot', () => {
    const { wrapper } = mountWithContextWatermark();

    const input = wrapper.get<HTMLInputElement>('[data-test="context-watermark-base-input"]');
    const row = input.element.closest('.setting-row') as HTMLElement;

    expect(row.querySelector('h2')?.textContent).toBe('上下文水位基准');
    expect(input.attributes('min')).toBe('50000');
    expect(input.attributes('max')).toBe('2000000');
  });

  it('shows an empty draft and disables saving while the watermark base is unset', () => {
    const { wrapper } = mountWithContextWatermark();

    expect(wrapper.get<HTMLInputElement>('[data-test="context-watermark-base-input"]').element.value).toBe('');
    expect(wrapper.get('[data-test="save-context-watermark-base"]').attributes('disabled')).toBeDefined();
  });

  it('rejects a watermark base below the minimum without calling the store', async () => {
    const { store, wrapper } = mountWithContextWatermark();
    const save = vi.spyOn(store, 'setContextWatermarkBase').mockResolvedValue(true);

    await wrapper.get('[data-test="context-watermark-base-input"]').setValue('49999');

    expect(wrapper.get('[data-test="context-watermark-base-error"]').text()).toContain('50000–2000000');
    expect(wrapper.get('[data-test="save-context-watermark-base"]').attributes('disabled')).toBeDefined();
    expect(save).not.toHaveBeenCalled();
  });

  it('rejects a watermark base above the maximum without calling the store', async () => {
    const { store, wrapper } = mountWithContextWatermark();
    const save = vi.spyOn(store, 'setContextWatermarkBase').mockResolvedValue(true);

    await wrapper.get('[data-test="context-watermark-base-input"]').setValue('2000001');

    expect(wrapper.get('[data-test="context-watermark-base-error"]').text()).toContain('50000–2000000');
    expect(wrapper.get('[data-test="save-context-watermark-base"]').attributes('disabled')).toBeDefined();
    expect(save).not.toHaveBeenCalled();
  });

  it('accepts 0 as the explicit no-baseline value and submits it', async () => {
    const { store, wrapper } = mountWithContextWatermark({ context_watermark_base: 500000 });
    const save = vi.spyOn(store, 'setContextWatermarkBase').mockResolvedValue(true);

    await wrapper.get('[data-test="context-watermark-base-input"]').setValue('0');

    expect(wrapper.find('[data-test="context-watermark-base-error"]').exists()).toBe(false);
    const button = wrapper.get('[data-test="save-context-watermark-base"]');
    expect(button.attributes('disabled')).toBeUndefined();

    await button.trigger('click');

    expect(save).toHaveBeenCalledWith(0);
  });

  it('saves an in-range watermark base through the bridge', async () => {
    const next = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      context_watermark_base: 800000,
      ...aiOutputDirFields,
      ...computerSettings,
      command_shell_options: [],
    };
    const setBase = vi.fn().mockResolvedValue({ ok: true, settings: next });
    (window as any).pywebview = { api: { set_context_watermark_base: setBase } };
    try {
      const { store, wrapper } = mountWithContextWatermark();
      const input = wrapper.get('[data-test="context-watermark-base-input"]');

      await input.setValue('800000');

      const button = wrapper.get('[data-test="save-context-watermark-base"]');
      expect(button.attributes('disabled')).toBeUndefined();

      await button.trigger('click');
      await flushPromises();

      expect(setBase).toHaveBeenCalledWith(800000);
      expect(store.systemSettings.context_watermark_base).toBe(800000);
    } finally {
      delete (window as any).pywebview;
    }
  });

  it('shows the inline error and rolls the draft back when saving the watermark base fails', async () => {
    const unchanged = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      context_watermark_base: 500000,
      ...aiOutputDirFields,
      ...computerSettings,
      command_shell_options: [],
    };
    const setBase = vi.fn().mockResolvedValue({ ok: false, msg: '范围错误', settings: unchanged });
    (window as any).pywebview = { api: { set_context_watermark_base: setBase } };
    try {
      const { wrapper } = mountWithContextWatermark({ context_watermark_base: 500000 });
      const input = wrapper.get<HTMLInputElement>('[data-test="context-watermark-base-input"]');
      expect(input.element.value).toBe('500000');

      await input.setValue('800000');
      await wrapper.get('[data-test="save-context-watermark-base"]').trigger('click');
      await flushPromises();

      expect(setBase).toHaveBeenCalledWith(800000);
      expect(wrapper.get('[data-test="context-watermark-base-error"]').text()).toContain('保存失败');
      expect(input.element.value).toBe('500000');
    } finally {
      delete (window as any).pywebview;
    }
  });

  it('saves the AI output directory through the store', async () => {
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
      command_shell_options: [],
    };
    const save = vi.spyOn(store, 'setAiOutputDir').mockResolvedValue(true);
    const wrapper = mount(SystemSettings);

    const input = wrapper.get('[data-test="ai-output-dir-input"]');
    expect(input.attributes('placeholder')).toBe('C:\\ycode-data\\tmp');

    await input.setValue('D:/ai_out');
    await wrapper.get('[data-test="save-ai-output-dir"]').trigger('click');

    expect(save).toHaveBeenCalledWith('D:/ai_out');
  });

  it('shows the error and keeps the draft when saving the AI output directory fails', async () => {
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
      command_shell_options: [],
    };
    vi.spyOn(store, 'setAiOutputDir').mockResolvedValue(false);
    const wrapper = mount(SystemSettings);

    await wrapper.get('[data-test="ai-output-dir-input"]').setValue('D:/ai_out');
    await wrapper.get('[data-test="save-ai-output-dir"]').trigger('click');
    await flushPromises();

    expect(wrapper.get('[data-test="ai-output-dir-error"]').text()).toContain('保存失败');
    expect(wrapper.get<HTMLInputElement>('[data-test="ai-output-dir-input"]').element.value).toBe('D:/ai_out');
  });

  it('picks the AI output directory from the folder dialog, fills the draft and saves it', async () => {
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
      command_shell_options: [],
    };
    const save = vi.spyOn(store, 'setAiOutputDir').mockResolvedValue(true);
    const pick = vi.spyOn(store, 'pickFolderPlain').mockImplementation(async (cb: (path: string) => void) => {
      cb('D:\\ai_out');
    });
    const wrapper = mount(SystemSettings);

    await wrapper.get('[data-test="pick-ai-output-dir"]').trigger('click');
    await flushPromises();

    expect(pick).toHaveBeenCalled();
    expect(wrapper.get<HTMLInputElement>('[data-test="ai-output-dir-input"]').element.value).toBe('D:\\ai_out');
    expect(save).toHaveBeenCalledWith('D:\\ai_out');
  });

  it('keeps the draft and saves nothing when the folder dialog is cancelled', async () => {
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
      command_shell_options: [],
    };
    const save = vi.spyOn(store, 'setAiOutputDir').mockResolvedValue(true);
    vi.spyOn(store, 'pickFolderPlain').mockImplementation(async () => {});
    const wrapper = mount(SystemSettings);

    await wrapper.get('[data-test="pick-ai-output-dir"]').trigger('click');
    await flushPromises();

    expect(wrapper.get<HTMLInputElement>('[data-test="ai-output-dir-input"]').element.value).toBe('');
    expect(save).not.toHaveBeenCalled();
  });

  function mountWithComputerSettings(overrides: Record<string, unknown> = {}) {
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
      ...overrides,
    } as typeof store.systemSettings;
    return { store, wrapper: mount(SystemSettings) };
  }

  it('renders the computer control section with both switches off and unavailable browser disabled', () => {
    const { wrapper } = mountWithComputerSettings();

    expect(wrapper.get('[data-test="browser-control-switch"]').attributes('aria-checked')).toBe('false');
    expect(wrapper.get('[data-test="computer-control-switch"]').attributes('aria-checked')).toBe('false');
    const chromeOption = wrapper.get('[data-test="browser-option-chrome"]');
    expect(chromeOption.attributes('disabled')).toBeDefined();
    expect(chromeOption.text()).toContain('未安装或不在 星瑶Code 的 PATH 中');
    expect(wrapper.get('[data-test="browser-option-edge"]').attributes('disabled')).toBeUndefined();
  });

  it('shows the vision requirement hint in the computer control section', () => {
    const { wrapper } = mountWithComputerSettings();

    const section = wrapper.get('[data-test="computer-settings-section"]');
    // 用户要求：明确提示电脑操控模型必须支持视觉（识图）与工具调用
    expect(section.text()).toContain('视觉');
    expect(section.text()).toContain('工具调用');
    expect(section.text()).toContain('自动');
  });

  it('asks the store to enable browser control when the switch is toggled', async () => {
    const { store, wrapper } = mountWithComputerSettings();
    const enable = vi.spyOn(store, 'setBrowserControlEnabled').mockResolvedValue(true);

    await wrapper.get('[data-test="browser-control-switch"]').trigger('click');

    expect(enable).toHaveBeenCalledWith(true);
  });

  it('asks the store to save the selected browser', async () => {
    const { store, wrapper } = mountWithComputerSettings({
      computer_browser_options: [
        ...computerSettings.computer_browser_options.slice(0, 1),
        {
          browser: 'chrome', label: 'Google Chrome', available: true,
          executable: 'C:\\chrome\\chrome.exe', unavailable_reason: '',
        },
      ],
    });
    const select = vi.spyOn(store, 'setComputerBrowser').mockResolvedValue(true);

    await wrapper.get<HTMLSelectElement>('[data-test="computer-browser-select"]').setValue('chrome');

    expect(select).toHaveBeenCalledWith('chrome');
  });

  it('disables the browser select while a computer run is active', () => {
    const { wrapper } = mountWithComputerSettings({
      computer_run: {
        ...computerSettings.computer_run,
        run_id: 'run-1',
        status: 'running',
        target: 'browser',
      },
    });

    expect(wrapper.get('[data-test="computer-browser-select"]').attributes('disabled')).toBeDefined();
  });

  it('shows the dedicated profile path and the exact privacy notice', () => {
    const { wrapper } = mountWithComputerSettings();

    expect(wrapper.get('[data-test="computer-profile-path"]').text()).toContain('browser-profiles\\edge');
    expect(wrapper.get('[data-test="computer-privacy-notice"]').text()).toBe(
      '开启后，当前页面或桌面截图会发送给当前模型 Provider；星瑶Code 不会逐动作询问。登录、验证码和凭据请在专用浏览器中由你手动完成。紧急停止：Ctrl+Alt+Esc。',
    );
  });

  it('shows the platform, browser and hotkey preflight results', () => {
    const { wrapper } = mountWithComputerSettings();

    const preflight = wrapper.get('[data-test="computer-preflight-list"]').text();
    expect(preflight).toContain('平台');
    expect(preflight).toContain('Microsoft Edge');
    expect(preflight).toContain('Ctrl+Alt+Esc');
    // 浏览器不可用必须显示原因，绝不静默换浏览器
    expect(preflight).toContain('未安装或不在 星瑶Code 的 PATH 中');
  });

  it('hides the clickable enable controls on the mobile viewport', async () => {
    vi.stubGlobal('matchMedia', vi.fn().mockImplementation((query: string) => ({
      matches: query.includes('768'),
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })));
    try {
      const { wrapper } = mountWithComputerSettings();

      expect(wrapper.find('[data-test="browser-control-switch"]').exists()).toBe(false);
      expect(wrapper.find('[data-test="computer-control-switch"]').exists()).toBe(false);
      expect(wrapper.find('[data-test="computer-browser-select"]').exists()).toBe(false);
      expect(wrapper.get('[data-test="computer-mobile-note"]').text()).toContain('桌面端');
      // 只读信息（隐私提示）仍可见
      expect(wrapper.find('[data-test="computer-privacy-notice"]').exists()).toBe(true);
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe('computer active model capability hint', () => {
  function mountWith(overrides: Record<string, unknown>) {
    setActivePinia(createPinia());
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
      ...overrides,
    } as typeof store.systemSettings;
    return mount(SystemSettings);
  }

  it('shows actionable hint when switches on but model ineligible', () => {
    const wrapper = mountWith({
      browser_control_enabled: true,
      computer_active_model_capability: {
        model: 'glm-5.3-flash', eligible: false,
        error_code: 'computer_model_not_capable',
        reason: '模型未声明视觉与工具调用能力（电脑操控要求两者齐备）',
      },
    });
    const hint = wrapper.get('[data-test="computer-model-capability-hint"]');
    expect(hint.text()).toContain('glm-5.3-flash');
    expect(hint.text()).toContain('不具备电脑操控资格');
    expect(hint.text()).toContain('视觉');
    expect(hint.classes()).toContain('blocked');
  });

  it('shows eligible summary when switches on and model qualifies', () => {
    const wrapper = mountWith({ browser_control_enabled: true });
    const hint = wrapper.get('[data-test="computer-diagnostics-capability-hint"]');
    expect(hint.text()).toContain('已具备电脑操控资格');
    expect(hint.classes()).not.toContain('blocked');
    expect(wrapper.find('[data-test="computer-model-capability-hint"]').exists()).toBe(false);
  });

  it('hides the hint when both switches are off', () => {
    const wrapper = mountWith({});
    expect(wrapper.find('[data-test="computer-model-capability-hint"]').exists()).toBe(false);
  });
});

describe('subagent switch', () => {
  const subagentApi = { set_subagent_enabled: vi.fn() };

  function mountWithSubagent(overrides: Record<string, unknown> = {}) {
    setActivePinia(createPinia());
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
      ...overrides,
    } as typeof store.systemSettings;
    return { store, wrapper: mount(SystemSettings) };
  }

  beforeEach(() => {
    vi.clearAllMocks();
    (window as any).pywebview = { api: subagentApi };
  });

  afterEach(() => {
    delete (window as any).pywebview;
  });

  it('renders the subagent switch as on when the snapshot enables it', () => {
    const { wrapper } = mountWithSubagent();

    const toggle = wrapper.get('[data-test="subagent-switch"]');
    expect(toggle.attributes('aria-checked')).toBe('true');
    expect(wrapper.get('[data-test="subagent-settings-section"]').text()).toContain('run_subagent');
  });

  it('turns the subagent switch off through the backend bridge', async () => {
    subagentApi.set_subagent_enabled.mockResolvedValue({ ok: true, settings: null });
    const { wrapper } = mountWithSubagent();

    await wrapper.get('[data-test="subagent-switch"]').trigger('click');
    await flushPromises();

    expect(subagentApi.set_subagent_enabled).toHaveBeenCalledTimes(1);
    expect(subagentApi.set_subagent_enabled).toHaveBeenCalledWith(false);
  });

  it('renders the subagent switch as off when the snapshot disables it', () => {
    const { wrapper } = mountWithSubagent({ subagent_enabled: false });

    expect(wrapper.get('[data-test="subagent-switch"]').attributes('aria-checked')).toBe('false');
  });
});

describe('component compatibility warnings', () => {
  const compApi = {
    download_playwright_component: vi.fn().mockResolvedValue({ ok: true }),
    download_search_component: vi.fn().mockResolvedValue({ ok: true }),
  };

  function mountWithComponents() {
    setActivePinia(createPinia());
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
    } as typeof store.systemSettings;
    store.playwrightComponent = {
      installed: true,
      version: '1.62.0',
      downloading: false,
      percent: 0,
      downloaded_bytes: 0,
      total_bytes: 0,
      error: '',
      stage: '',
      dir: '',
      outdated: true,
      version_compatible: false,
      version_warning: '组件 Python ABI（cp312）与当前程序（cp314）不兼容，请在「设置 → 电脑操控」重新下载组件',
    };
    store.searchComponent = {
      installed: true,
      version: '9.14.4',
      downloading: false,
      percent: 0,
      downloaded_bytes: 0,
      total_bytes: 0,
      error: '',
      stage: '',
      dir: '',
      outdated: true,
      version_compatible: false,
      version_warning: '组件 Python ABI（cp312）与当前程序（cp314）不兼容，请在「设置 → 网页搜索」重新下载组件',
    };
    return { store, wrapper: mount(SystemSettings) };
  }

  beforeEach(() => {
    vi.clearAllMocks();
    (window as any).pywebview = { api: compApi };
  });

  afterEach(() => {
    delete (window as any).pywebview;
  });

  it('shows outdated badge, warning text, and redownload button when incompatible', async () => {
    const { wrapper } = mountWithComponents();

    expect(wrapper.get('[data-test="playwright-component-outdated"]').text()).toContain('不兼容');
    expect(wrapper.get('[data-test="playwright-component-warning"]').text()).toContain('cp312');
    const pwBtn = wrapper.get('[data-test="playwright-component-download"]');
    expect(pwBtn.text()).toContain('重新下载');
    await pwBtn.trigger('click');
    await flushPromises();
    expect(compApi.download_playwright_component).toHaveBeenCalledTimes(1);

    expect(wrapper.get('[data-test="search-component-outdated"]').text()).toContain('不兼容');
    expect(wrapper.get('[data-test="search-component-warning"]').text()).toContain('cp312');
    const searchBtn = wrapper.get('[data-test="search-component-download"]');
    expect(searchBtn.text()).toContain('重新下载');
    await searchBtn.trigger('click');
    await flushPromises();
    expect(compApi.download_search_component).toHaveBeenCalledTimes(1);
  });
});

describe('data directory migration row', () => {
  afterEach(() => {
    delete (window as any).pywebview;
    delete (window as any).__ycRemoteBridge;
    delete (window as any).__ycMobileShimLoaded;
  });

  function mountWithDataDir(dataDir: Record<string, any>) {
    setActivePinia(createPinia());
    const store = useAppStore();
    store.systemSettings = {
      command_shell: 'auto',
      command_shell_available: true,
      command_shell_error: '',
      remote_token_ttl: 86400,
      ...turnStepLimitFields,
      ...contextWatermarkFields,
      ...aiOutputDirFields,
      ...computerSettings,
      data_dir: dataDir as any,
    } as typeof store.systemSettings;
    store.dataMigrationStatus = dataDir as any;
    return { store, wrapper: mount(SystemSettings) };
  }

  it('renders legacy_active, already_new, remnants, custom_dir, cleanup_pending, conflict, and in_progress states', async () => {
    // 1. legacy_active
    const { wrapper: wLegacy } = mountWithDataDir({
      state: 'legacy_active',
      active_dir: 'C:\\Users\\demo\\.ycode',
      legacy_dir: 'C:\\Users\\demo\\.ycode',
      target_dir: 'C:\\Users\\demo\\.xingyaocode',
      is_custom: false,
      has_legacy_remnants: false,
      can_migrate: true,
      can_check_remnants: false,
      can_retry_cleanup: false,
      in_progress: false,
    });
    expect(wLegacy.get('[data-test="data-dir-migrate-btn"]').text()).toContain('迁移数据');
    expect(wLegacy.get('[data-test="data-dir-target-path"]').text()).toContain('.xingyaocode');

    // 2. already_new without remnants
    const { wrapper: wClean } = mountWithDataDir({
      state: 'already_new',
      active_dir: 'C:\\Users\\demo\\.xingyaocode',
      legacy_dir: 'C:\\Users\\demo\\.ycode',
      target_dir: 'C:\\Users\\demo\\.xingyaocode',
      is_custom: false,
      has_legacy_remnants: false,
      tx_stage: 'DONE',
      can_migrate: false,
      can_check_remnants: false,
      can_retry_cleanup: false,
      in_progress: false,
    });
    expect(wClean.get('[data-test="data-dir-badge"]').text()).toContain('清理完成');
    expect(wClean.find('[data-test="data-dir-migrate-btn"]').exists()).toBe(false);
    expect(wClean.find('[data-test="data-dir-check-remnants-btn"]').exists()).toBe(false);

    // 3. already_new with remnants
    const { wrapper: wRem } = mountWithDataDir({
      state: 'already_new',
      active_dir: 'C:\\Users\\demo\\.xingyaocode',
      legacy_dir: 'C:\\Users\\demo\\.ycode',
      target_dir: 'C:\\Users\\demo\\.xingyaocode',
      is_custom: false,
      has_legacy_remnants: true,
      can_migrate: false,
      can_check_remnants: true,
      can_retry_cleanup: false,
      in_progress: false,
    });
    expect(wRem.get('[data-test="data-dir-description"]').text()).toContain('发现旧目录内容');
    expect(wRem.get('[data-test="data-dir-check-remnants-btn"]').text()).toContain('检查旧目录');

    // 4. custom_dir
    const { wrapper: wCustom } = mountWithDataDir({
      state: 'custom_dir',
      active_dir: 'D:\\custom-data',
      legacy_dir: 'C:\\Users\\demo\\.ycode',
      target_dir: 'C:\\Users\\demo\\.xingyaocode',
      is_custom: true,
      custom_env_var: 'XINGYAOCODE_DATA_DIR',
      has_legacy_remnants: false,
      can_migrate: false,
      can_check_remnants: false,
      can_retry_cleanup: false,
      in_progress: false,
    });
    expect(wCustom.get('[data-test="data-dir-badge"]').text()).toContain('XINGYAOCODE_DATA_DIR');
    expect(wCustom.find('[data-test="data-dir-migrate-btn"]').exists()).toBe(false);

    // 5. cleanup_pending
    const { wrapper: wPending } = mountWithDataDir({
      state: 'cleanup_pending',
      active_dir: 'C:\\Users\\demo\\.xingyaocode',
      legacy_dir: 'C:\\Users\\demo\\.ycode',
      target_dir: 'C:\\Users\\demo\\.xingyaocode',
      is_custom: false,
      has_legacy_remnants: true,
      can_migrate: false,
      can_check_remnants: true,
      can_retry_cleanup: true,
      in_progress: false,
    });
    expect(wPending.get('[data-test="data-dir-retry-cleanup-btn"]').text()).toContain('重试清理');

    // 6. dual_dir_conflict
    const { wrapper: wConflict } = mountWithDataDir({
      state: 'dual_dir_conflict',
      active_dir: 'C:\\Users\\demo\\.xingyaocode',
      legacy_dir: 'C:\\Users\\demo\\.ycode',
      target_dir: 'C:\\Users\\demo\\.xingyaocode',
      is_custom: false,
      has_legacy_remnants: true,
      can_migrate: false,
      can_check_remnants: false,
      can_retry_cleanup: false,
      in_progress: false,
    });
    expect(wConflict.get('[data-test="data-dir-conflict-btn"]').text()).toContain('核对并选择目录');

    // 7. in_progress
    const { wrapper: wProg } = mountWithDataDir({
      state: 'migration_in_progress',
      active_dir: 'C:\\Users\\demo\\.ycode',
      legacy_dir: 'C:\\Users\\demo\\.ycode',
      target_dir: 'C:\\Users\\demo\\.xingyaocode',
      is_custom: false,
      has_legacy_remnants: false,
      can_migrate: false,
      can_check_remnants: false,
      can_retry_cleanup: false,
      in_progress: true,
      progress: { stage: 'STAGED', label: '正在复制用户文件…' },
    });
    expect(wProg.get('[data-test="data-dir-progress-btn"]').text()).toContain('查看进度');
  });

  it('hides data directory controls on remote/mobile bridge', () => {
    (window as any).__ycRemoteBridge = true;
    const { wrapper } = mountWithDataDir({
      state: 'legacy_active',
      active_dir: 'C:\\Users\\demo\\.ycode',
      legacy_dir: 'C:\\Users\\demo\\.ycode',
      target_dir: 'C:\\Users\\demo\\.xingyaocode',
      is_custom: false,
      has_legacy_remnants: false,
      can_migrate: true,
      can_check_remnants: false,
      can_retry_cleanup: false,
      in_progress: false,
    });
    expect(wrapper.find('[data-test="data-dir-row"]').exists()).toBe(false);
  });
});
