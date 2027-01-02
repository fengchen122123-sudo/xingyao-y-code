import { readFileSync } from 'node:fs';
import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, expect, it, vi } from 'vitest';
import KimiEmptyState from './KimiEmptyState.vue';
import { useAppStore } from '../stores/appStore';
import { resetGreetingHistory } from '../utils/emptyStateGreeting';

beforeEach(() => {
  setActivePinia(createPinia());
  resetGreetingHistory();
});

it('keeps the new conversation send button enabled while another session runs', () => {
  const store = useAppStore();
  store.currentSessionName = '';
  store.running = true;
  store.pendingWorkdir = 'GLOBAL';
  store.sessionRuntimeByName['session-a'] = {
    messages: [], streamingText: '', thinkingText: '', running: true, subagentTasks: [],
  };
  store.sessionRuntimeByName['__pending__:GLOBAL'] = {
    messages: [], streamingText: '', thinkingText: '', running: false, subagentTasks: [],
  };

  const wrapper = mount(KimiEmptyState);

  expect(wrapper.get('.kimi-send-btn').attributes('disabled')).toBeUndefined();
  wrapper.unmount();
});

it('makes the large new-conversation surfaces follow the transparent workspace surface', () => {
  const appStyles = readFileSync('src/style.css', 'utf8');
  const style = document.createElement('style');
  style.textContent = appStyles
    .replaceAll('var(--theme-region-surface-panel)', 'transparent')
    .replaceAll('var(--theme-region-surface)', 'transparent')
    .replaceAll('var(--bg1)', '#ffffff');
  document.head.append(style);

  const workspace = document.createElement('div');
  workspace.dataset.themeRegion = 'workspace';
  workspace.style.setProperty('--bg1', '#ffffff');
  workspace.style.setProperty('--theme-region-surface', 'transparent');
  workspace.style.setProperty('--theme-region-surface-panel', 'transparent');

  const card = document.createElement('div');
  card.className = 'kimi-card';
  const workdir = document.createElement('div');
  workdir.className = 'kimi-footer-workdir';
  workspace.append(card, workdir);
  document.body.append(workspace);

  expect(getComputedStyle(card).backgroundColor).toBe('rgba(0, 0, 0, 0)');
  expect(getComputedStyle(workdir).backgroundColor).toBe('rgba(0, 0, 0, 0)');

  workspace.remove();
  style.remove();
});

it('未落库新会话离开空状态页后重新挂载仍恢复文字草稿', async () => {
  const store = useAppStore();
  store.currentSessionName = '';
  store.pendingWorkdir = 'GLOBAL';

  let wrapper = mount(KimiEmptyState);
  const editor = wrapper.get('.ce-input');
  editor.element.textContent = '新会话尚未发送的内容';
  await editor.trigger('input');
  wrapper.unmount();

  wrapper = mount(KimiEmptyState);
  expect(wrapper.get('.ce-input').element.textContent).toBe('新会话尚未发送的内容');
  wrapper.unmount();
});

it('does not show the removed sandbox toggle or duplicate git branch in the hero composer', async () => {
  const { useGitStore } = await import('../stores/gitStore');
  const gitStore = useGitStore();
  gitStore.snapshot = {
    branch_name: 'dev', head_state: 'clean', head_oid: 'abcd1234',
    ahead: 0, behind: 0, staged: [], unstaged: [], untracked: [],
    conflicts: [], operation_kind: 'idle',
  } as any;

  const wrapper = mount(KimiEmptyState);

  expect(wrapper.find('[data-test="hero-git-branch"]').exists()).toBe(false);
  expect(wrapper.find('[data-test="hero-sandbox-button"]').exists()).toBe(false);
  expect(wrapper.find('[data-test="permission-button"]').exists()).toBe(true);
  wrapper.unmount();
});

it('空态页不显示 Beta 标签，并按项目工作区与自由对话动态加载推荐提示词（点击回填）', async () => {
  const get_workspace_prompt_suggestions = vi.fn(async (workdir: string) => ({
    ok: true,
    workdir,
    suggestions:
      workdir === 'GLOBAL'
        ? [
            { id: 'g1', label: '拆解思路与方案对比', prompt: '先帮我拆解核心目标并对比方案' },
            { id: 'g2', label: '梳理今日待办与优先级', prompt: '列出今天先做什么后做什么' },
          ]
        : [
            { id: 's1', label: '核对 181/184 双稿', prompt: '请核对小说 181/184 双稿差异' },
            { id: 's2', label: '运行第 3 轮回归', prompt: '运行回归脚本扫字数' },
          ],
  }));
  (window as any).pywebview = { api: { get_workspace_prompt_suggestions } };

  const store = useAppStore();
  store.currentSessionName = '';
  store.workdir = 'D:\\小说';
  store.currentWorkdirLabel = '小说';

  const wrapper = mount(KimiEmptyState);
  expect(wrapper.find('.kimi-beta').exists()).toBe(false);

  await new Promise((r) => setTimeout(r, 0));
  await wrapper.vm.$nextTick();

  expect(get_workspace_prompt_suggestions).toHaveBeenCalledWith('D:\\小说', null);
  const chips = wrapper.findAll('[data-test="project-prompt-chip"]');
  expect(chips).toHaveLength(2);
  expect(chips[0].text()).toBe('核对 181/184 双稿');

  await chips[0].trigger('click');
  expect(wrapper.get('.ce-input').text()).toBe('请核对小说 181/184 双稿差异');

  store.workdir = '';
  store.currentWorkdirLabel = '对话';
  await new Promise((r) => setTimeout(r, 0));
  await wrapper.vm.$nextTick();
  expect(get_workspace_prompt_suggestions).toHaveBeenCalledWith('GLOBAL', null);
  const globalChips = wrapper.findAll('[data-test="project-prompt-chip"]');
  expect(globalChips).toHaveLength(2);
  expect(globalChips[0].text()).toBe('拆解思路与方案对比');

  delete (window as any).pywebview;
  wrapper.unmount();
});

it('空态页按 Enter 发送首条消息后清空输入框与新会话 composerText', async () => {
  const send_user_message = vi.fn().mockResolvedValue({ ok: true });
  const get_sessions = vi.fn().mockResolvedValue({ ok: true, sessions: [] });
  (window as any).pywebview = { api: { send_user_message, get_sessions } };

  const store = useAppStore();
  store.currentSessionName = '';
  store.pendingWorkdir = 'GLOBAL';

  const wrapper = mount(KimiEmptyState);
  const editor = wrapper.get('.ce-input');
  editor.element.textContent = '首条提问内容';
  await editor.trigger('input');

  await editor.trigger('keydown', { key: 'Enter' });
  await new Promise((r) => setTimeout(r, 0));

  expect(send_user_message).toHaveBeenCalledTimes(1);
  expect(send_user_message.mock.calls[0][0]).toBe('首条提问内容');
  expect(store.currentSessionName).toMatch(/^session_[0-9a-f]{6}$/);
  expect(store._getSessionRuntime().composerText).toBe('');
  expect(editor.element.textContent).toBe('');

  delete (window as any).pywebview;
  wrapper.unmount();
});

it('空态页斜杠选择技能显示星盘图标与胶囊，删除时整块删除', async () => {
  const store = useAppStore();
  store.currentSessionName = '';
  store.pendingWorkdir = 'GLOBAL';
  store.skills = [
    { id: 's1', name: '排版', short_id: 'gzh-design', description: '公众号排版', enabled: true } as any,
  ];

  const wrapper = mount(KimiEmptyState, { attachTo: document.body });
  const editor = wrapper.get('.ce-input');
  editor.element.textContent = '/g';
  window.getSelection()!.collapse(editor.element, 1);
  await editor.trigger('input');

  const sgItems = wrapper.findAll('.sg-item');
  expect(sgItems).toHaveLength(1);
  expect(sgItems[0].find('.sg-icon svg polygon').exists()).toBe(true);

  await editor.trigger('keydown', { key: 'Enter' });
  expect(editor.find('.ce-chip-skill').exists()).toBe(true);
  expect(editor.find('.ce-chip-skill .ce-chip-label').text()).toBe('gzh-design');
  expect(store._getSessionRuntime().composerText).toBe('/gzh-design ');

  const skillChip = editor.element.querySelector('.ce-chip-skill') as HTMLElement;
  skillChip.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
  await editor.trigger('keydown', { key: 'Backspace' });
  expect(editor.find('.ce-chip-skill').exists()).toBe(false);
  expect(store._getSessionRuntime().composerText).toBe(' ');
  wrapper.unmount();
});

it('空态页斜杠选择内置命令（如 /goal）显示为胶囊且删除整块删除', async () => {
  const store = useAppStore();
  store.currentSessionName = '';
  store.pendingWorkdir = 'GLOBAL';
  store.slashCommands = [
    { name: '/goal', usage: '/goal <目标>', summary: '目标模式', kind: 'hybrid' } as any,
  ];

  const wrapper = mount(KimiEmptyState, { attachTo: document.body });
  const editor = wrapper.get('.ce-input');
  editor.element.textContent = '/go';
  window.getSelection()!.collapse(editor.element, 1);
  await editor.trigger('input');

  await editor.trigger('keydown', { key: 'Enter' });
  expect(editor.find('.ce-chip-command').exists()).toBe(true);
  expect(editor.find('.ce-chip-command .ce-chip-label').text()).toBe('goal');
  expect(store._getSessionRuntime().composerText).toBe('/goal ');

  const cmdChip = editor.element.querySelector('.ce-chip-command') as HTMLElement;
  cmdChip.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true }));
  await editor.trigger('keydown', { key: 'Delete' });
  expect(editor.find('.ce-chip-command').exists()).toBe(false);
  expect(store._getSessionRuntime().composerText).toBe(' ');
  wrapper.unmount();
});

it('收到 workspace_prompt_suggestions_updated 后平滑升级为 AI 提示，且支持点击换一批', async () => {
  const get_workspace_prompt_suggestions = vi.fn(
    async (workdir: string, _snap?: unknown, forceRefresh?: boolean) => ({
      ok: true,
      workdir,
      source: forceRefresh ? ('ai' as const) : ('heuristic' as const),
      refreshing: true,
      suggestions: [
        { id: 'h1', label: '检视 2 处未提交改动', prompt: '查看改动' },
      ],
    }),
  );
  (window as any).pywebview = { api: { get_workspace_prompt_suggestions } };

  const store = useAppStore();
  store.currentSessionName = '';
  store.workdir = 'D:\\proj';
  store.currentWorkdirLabel = 'proj';

  const wrapper = mount(KimiEmptyState);
  await new Promise((r) => setTimeout(r, 0));
  await wrapper.vm.$nextTick();

  expect(get_workspace_prompt_suggestions).toHaveBeenCalledWith('D:\\proj', null);
  expect(wrapper.find('[data-test="project-prompt-refresh"]').attributes('disabled')).toBeDefined();

  // 其他工作区的事件应被忽略
  store.handleBridgeEvent({
    type: 'workspace_prompt_suggestions_updated',
    data: {
      workdir: 'D:\\other',
      source: 'ai',
      refreshing: false,
      suggestions: [{ id: 'x', label: '不应覆盖', prompt: 'x' }],
    },
  });
  expect(wrapper.findAll('[data-test="project-prompt-chip"]')[0].text()).toBe('检视 2 处未提交改动');

  // 当前工作区的 AI 升级事件到达后替换胶囊、展示 sparkle 并结束刷新态
  store.handleBridgeEvent({
    type: 'workspace_prompt_suggestions_updated',
    data: {
      workdir: 'D:\\proj',
      source: 'ai',
      refreshing: false,
      suggestions: [
        { id: 'ai-ws-1', label: '排查登录保活边界', prompt: '检查保活重连测试' },
        { id: 'ai-ws-2', label: '复查追问组件样式', prompt: '核对 TurnGroup 样式' },
      ],
    },
  });
  await wrapper.vm.$nextTick();

  const chips = wrapper.findAll('[data-test="project-prompt-chip"]');
  expect(chips).toHaveLength(2);
  expect(chips[0].text()).toContain('排查登录保活边界');
  expect(chips[0].classes()).toContain('is-ai');
  expect(chips[0].find('svg.app-icon').exists()).toBe(true);
  const refreshBtn = wrapper.get('[data-test="project-prompt-refresh"]');
  expect(refreshBtn.attributes('disabled')).toBeUndefined();

  await refreshBtn.trigger('click');
  await new Promise((r) => setTimeout(r, 0));
  expect(get_workspace_prompt_suggestions).toHaveBeenLastCalledWith('D:\\proj', null, true);

  delete (window as any).pywebview;
  wrapper.unmount();
});

it('自由对话模式（GLOBAL）同样接收 AI 升级事件并支持换一批', async () => {
  const get_workspace_prompt_suggestions = vi.fn(
    async (workdir: string, _snap?: unknown, forceRefresh?: boolean) => ({
      ok: true,
      workdir,
      source: forceRefresh ? ('ai' as const) : ('heuristic' as const),
      refreshing: true,
      suggestions: [
        { id: 'global-brainstorm', label: '拆解思路与方案对比', prompt: '帮我拆解方案' },
      ],
    }),
  );
  (window as any).pywebview = { api: { get_workspace_prompt_suggestions } };

  const store = useAppStore();
  store.currentSessionName = '';
  store.workdir = '';
  store.currentWorkdirLabel = '对话';

  const wrapper = mount(KimiEmptyState);
  await new Promise((r) => setTimeout(r, 0));
  await wrapper.vm.$nextTick();

  expect(get_workspace_prompt_suggestions).toHaveBeenCalledWith('GLOBAL', null);

  store.handleBridgeEvent({
    type: 'workspace_prompt_suggestions_updated',
    data: {
      workdir: 'GLOBAL',
      source: 'ai',
      refreshing: false,
      suggestions: [
        { id: 'ai-ws-1', label: '延续近期周报整理', prompt: '继续按三段结构写这周周报' },
      ],
    },
  });
  await wrapper.vm.$nextTick();

  const chips = wrapper.findAll('[data-test="project-prompt-chip"]');
  expect(chips).toHaveLength(1);
  expect(chips[0].text()).toContain('延续近期周报整理');
  expect(chips[0].classes()).toContain('is-ai');

  await wrapper.get('[data-test="project-prompt-refresh"]').trigger('click');
  await new Promise((r) => setTimeout(r, 0));
  expect(get_workspace_prompt_suggestions).toHaveBeenLastCalledWith('GLOBAL', null, true);

  delete (window as any).pywebview;
  wrapper.unmount();
});

it('空态页标题悬停提示按当前时间段展示问候语，响应自定义助手名并在跨时段后自动切换', async () => {
  vi.useFakeTimers();
  const randomSpy = vi.spyOn(Math, 'random').mockReturnValue(0);
  try {
    vi.setSystemTime(new Date(2026, 5, 1, 7, 30, 0));
    const store = useAppStore();
    store.agentName = '星瑶';

    const wrapper = mount(KimiEmptyState);
    expect(wrapper.get('[data-test="empty-greeting-title"]').attributes('title')).toBe('早安，让星瑶帮你开启今天');

    store.agentName = '小星';
    await wrapper.vm.$nextTick();
    expect(wrapper.get('[data-test="empty-greeting-title"]').attributes('title')).toBe('早安，让小星帮你开启今天');

    vi.setSystemTime(new Date(2026, 5, 1, 18, 5, 0));
    vi.advanceTimersByTime(60_000);
    await wrapper.vm.$nextTick();
    const eveningFirst = wrapper.get('[data-test="empty-greeting-title"]').attributes('title');
    expect(eveningFirst).toBe('傍晚好，让小星帮你收尾今天');

    // 切换工作区时随机换一条不重复的同时间段问候语
    store.workdir = 'D:\\another-project';
    await wrapper.vm.$nextTick();
    const eveningSecond = wrapper.get('[data-test="empty-greeting-title"]').attributes('title');
    expect(eveningSecond).not.toBe(eveningFirst);
    expect(eveningSecond).toContain('小星');

    wrapper.unmount();
  } finally {
    randomSpy.mockRestore();
    vi.useRealTimers();
  }
});

it('空白新会话页内的提示横幅渲染 emptyStateNotice，可点关闭，不写入消息流', async () => {
  const store = useAppStore();
  store.currentSessionName = '';
  store.pendingWorkdir = 'GLOBAL';
  store.notifyChatLocal('未获取到文件路径，请重试或改用「＋」按钮选择文件', 'notice');

  const wrapper = mount(KimiEmptyState);
  const notice = wrapper.get('[data-test="empty-state-notice"]');
  expect(notice.text()).toContain('未获取到文件路径，请重试或改用「＋」按钮选择文件');
  expect(store.messages).toHaveLength(0);

  await wrapper.get('[data-test="empty-state-notice-close"]').trigger('click');
  expect(store.emptyStateNotice).toBeNull();
  expect(wrapper.find('[data-test="empty-state-notice"]').exists()).toBe(false);
  wrapper.unmount();
});

it('在新会话选择已有历史的项目时保持草稿页，切回普通对话不打开历史', async () => {
  const store = useAppStore();
  store.sessionGroups = [{
    folder_name: 'demo', folder_path: 'D:\\demo', is_current: false, is_global: false,
    sessions: [{ name: 'prev', display_name: '已保存会话', updated_at: '' }],
  }] as typeof store.sessionGroups;
  const switchSession = vi.spyOn(store, 'switchSession');
  const wrapper = mount(KimiEmptyState);
  expect(wrapper.get('.kimi-title').text()).toBe('今天想做点什么？');
  await wrapper.get('.kimi-bar-left .kimi-footer-workdir').trigger('click');
  await wrapper.get('.workdir-item').trigger('click');
  expect(store.pendingWorkdir).toBe('D:\\demo');
  expect(wrapper.get('.kimi-title').text()).toBe('想在 demo 里做什么？');
  await wrapper.get('.kimi-footer-workdir').trigger('click');
  await wrapper.get('.workdir-item').trigger('click');
  expect(store.pendingWorkdir).toBe('GLOBAL');
  expect(switchSession).not.toHaveBeenCalled();
  wrapper.unmount();
});

it.each(['local', 'remote'])('%s 引入新目录后首条消息归入选中的项目', async mode => {
  const store = useAppStore();
  await store.createGlobalSession();
  const workdir = 'D:\\demo';
  const pick = vi.fn(async () => ({ ok: true, workdir, file_tree: [] }));
  (window as any).pywebview = { api: { select_workspace_folder: pick, select_workspace_by_path: pick } };
  try {
    if (mode === 'local') await store.openWorkspaceFolder();
    else {
      store.remoteDirBrowser.selected = workdir;
      await store.confirmRemoteWorkspace();
    }
    expect(pick).toHaveBeenCalledOnce();
    expect(store.pendingWorkdir).toBe(workdir);
    expect(store.currentSessionName).toBe('');
  } finally {
    delete (window as any).pywebview;
  }

});

it('空白新会话页问候标题下渲染她的小日子一行', async () => {
  const companion_brief = vi.fn(async () => ({
    ok: true,
    line: '认识第 12 天 · 你离开了 2 天 · 她在惦记：搞懂 auth 模块的重试逻辑',
  }));
  (window as any).pywebview = { api: { companion_brief } };

  const wrapper = mount(KimiEmptyState);
  await flushPromises();

  const line = wrapper.get('[data-test="empty-companion-line"]');
  expect(line.text()).toContain('认识第 12 天');
  expect(companion_brief).toHaveBeenCalled();

  delete (window as any).pywebview;
  wrapper.unmount();
});

it('companion_brief 返回空行时不渲染那一行', async () => {
  (window as any).pywebview = {
    api: { companion_brief: vi.fn(async () => ({ ok: true, line: '' })) },
  };

  const wrapper = mount(KimiEmptyState);
  await flushPromises();

  expect(wrapper.find('[data-test="empty-companion-line"]').exists()).toBe(false);

  delete (window as any).pywebview;
  wrapper.unmount();
});
