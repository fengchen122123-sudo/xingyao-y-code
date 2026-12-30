import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, expect, it, vi } from 'vitest';
import { useAppStore } from './appStore';


beforeEach(() => {
  setActivePinia(createPinia());
  delete (window as any).pywebview;
});

it('notifyChat pushes a notice message into the current conversation', () => {
  const store = useAppStore();
  store.currentSessionName = 's1';
  store.messages.push({ role: 'user', content: '你好' } as never);

  store.notifyChat('已中断当前回合');

  const last = store.messages[store.messages.length - 1];
  expect(last.role).toBe('notice');
  expect(last.content).toBe('已中断当前回合');
});

// 空白新会话页（欢迎页）上的提示不得写进消息流：messages 变非空会让
// App.vue 立刻离开空态页切到对话视图（用户反馈的"页面跳转"）。
it('空白新会话页的提示落在 emptyStateNotice，不写消息流也不切走空态页', () => {
  const store = useAppStore();
  store.currentSessionName = '';
  store.pendingWorkdir = 'GLOBAL';

  store.notifyChat('未获取到文件路径，请重试或改用「＋」按钮选择文件');

  expect(store.messages).toHaveLength(0);
  expect(store.emptyStateNotice).toEqual({
    message: '未获取到文件路径，请重试或改用「＋」按钮选择文件',
    kind: 'notice',
  });
  // 同一条提示重复到达不重复刷新
  store.notifyChat('未获取到文件路径，请重试或改用「＋」按钮选择文件');
  expect(store.emptyStateNotice?.message).toBe('未获取到文件路径，请重试或改用「＋」按钮选择文件');

  store.dismissEmptyStateNotice();
  expect(store.emptyStateNotice).toBeNull();
});

it('notice 桥事件落到空白新会话页时同样走 emptyStateNotice', () => {
  const store = useAppStore();
  store.currentSessionName = '';

  store.handleBridgeEvent({
    type: 'notice',
    data: { message: '暂不支持直接粘贴文件夹，请粘贴文件或使用 @ 引用', kind: 'notice', session_name: '' },
  } as any);

  expect(store.messages).toHaveLength(0);
  expect(store.emptyStateNotice?.message).toBe('暂不支持直接粘贴文件夹，请粘贴文件或使用 @ 引用');
});

it('切走会话或发送消息后清空空态页提示，不残留到下一次新建会话', async () => {
  const store = useAppStore();
  store.currentSessionName = '';
  store.notifyChatLocal('提示 A', 'notice');
  expect(store.emptyStateNotice?.message).toBe('提示 A');

  await store.createGlobalSession();
  expect(store.emptyStateNotice).toBeNull();

  store.notifyChatLocal('提示 B', 'notice');
  expect(store.emptyStateNotice?.message).toBe('提示 B');
  await store.sendMessage('你好');
  expect(store.emptyStateNotice).toBeNull();
});

it('notifyModal opens a single-button notice modal that stays until confirmed', () => {
  const store = useAppStore();

  store.notifyModal('检查更新', '当前已是最新版本');

  expect(store.confirmModal.show).toBe(true);
  expect(store.confirmModal.notice).toBe(true);
  expect(store.confirmModal.title).toBe('检查更新');
  expect(store.confirmModal.message).toBe('当前已是最新版本');
  expect(store.confirmModal.confirmLabel).toBe('确定');

  store.resolveConfirm(false);
  expect(store.confirmModal.show).toBe(false);
});

it('notice modal resolves a pending confirm as cancel instead of leaving it dangling', async () => {
  const store = useAppStore();
  let answer: boolean | null = null;
  store.askConfirm('删除模型', '删除后需重新添加', '确定删除？').then((ok) => { answer = ok; });

  store.notifyModal('提示', '后台任务已完成');
  expect(store.confirmModal.notice).toBe(true);
  // promise reaction 需要宏任务 tick 后才落定（单微任务 tick 不可靠）
  await new Promise(r => setTimeout(r, 0));
  expect(answer).toBe(false);

  store.resolveConfirm(true);
  expect(store.confirmModal.show).toBe(false);
});

// 空会话（欢迎页）中切换权限模式/推理强度/沙盒：提示不得插入消息流，
// 否则 notice 会让空状态页消失，表现为"页面跳转"（与 setModel 同款守卫）。
it('setPermissionMode 在空会话静默生效，不产生 notice', async () => {
  (window as any).pywebview = {
    api: { set_permission_mode: vi.fn(async () => ({ ok: true, permission_mode: 'auto' })) },
  };
  const store = useAppStore();

  await store.setPermissionMode('auto' as never);

  expect(store.permissionMode).toBe('auto');
  expect(store.messages.length).toBe(0);
});

it('setPermissionMode 在已有对话中静默切换，不向消息流插入提示条', async () => {
  (window as any).pywebview = {
    api: {
      set_permission_mode: vi.fn(async () => ({ ok: true, permission_mode: 'full' })),
    },
  };
  const store = useAppStore();
  store.messages.push({ role: 'user', content: '你好' } as never);

  await store.setPermissionMode('full');

  expect(store.permissionMode).toBe('full');
  expect(store.messages).toHaveLength(1);
});

it('setPermissionMode 失败时即使在空会话也保留失败提示', async () => {
  (window as any).pywebview = {
    api: { set_permission_mode: vi.fn(async () => ({ ok: false, msg: '模式非法' })) },
  };
  const store = useAppStore();

  await store.setPermissionMode('auto' as never);

  // 空白新会话页不写消息流：失败提示落在空态页提示条上，仍可见
  expect(store.messages).toHaveLength(0);
  expect(store.emptyStateNotice?.message).toContain('权限模式调整失败');
});

it('setPermissionMode 切到 auto_decision 且后端返回 decision_warning 时弹窗提示且不污染消息流', async () => {
  (window as any).pywebview = {
    api: {
      set_permission_mode: vi.fn(async () => ({
        ok: true,
        permission_mode: 'auto_decision',
        decision_warning: '决策模型（JEV）尚未启用',
      })),
    },
  };
  const store = useAppStore();

  await store.setPermissionMode('auto_decision');

  expect(store.permissionMode).toBe('auto_decision');
  expect(store.messages).toHaveLength(0);
  expect(store.confirmModal.show).toBe(true);
  expect(store.confirmModal.notice).toBe(true);
  expect(store.confirmModal.message).toContain('尚未启用');
});

it('decision_settings_changed 事件同步 decisionEnabled，关闭时将 auto_decision 回落到 confirm', () => {
  const store = useAppStore();
  store.permissionMode = 'auto_decision';
  store.decisionEnabled = true;

  store.handleBridgeEvent({
    type: 'decision_settings_changed',
    data: { enabled: false, permission_mode: 'confirm' },
  } as any);

  expect(store.decisionEnabled).toBe(false);
  expect(store.permissionMode).toBe('confirm');
});

it('桥可用时 notifyChat 经 post_notice 广播，本地不直接插入（等事件回环）', () => {
  const postNotice = vi.fn(async () => ({ ok: true }));
  (window as any).pywebview = { api: { post_notice: postNotice } };
  const store = useAppStore();
  store.currentSessionName = 's1';
  store.messages.push({ role: 'user', content: '你好' } as never);

  store.notifyChat('已切换活动模型: k3');

  expect(postNotice).toHaveBeenCalledWith('已切换活动模型: k3', 's1', 'notice');
  // 本地不直插：等 notice 桥事件回环后统一插入，避免发起端重复
  expect(store.messages).toHaveLength(1);
});

it('post_notice 调用失败时降级为本地插入', async () => {
  (window as any).pywebview = {
    api: { post_notice: vi.fn(async () => { throw new Error('桥断开'); }) },
  };
  const store = useAppStore();
  store.currentSessionName = 's1';
  store.messages.push({ role: 'user', content: '你好' } as never);

  store.notifyChat('提示内容');
  await new Promise(r => setTimeout(r, 0));

  const last = store.messages[store.messages.length - 1];
  expect(last.role).toBe('notice');
  expect(last.content).toBe('提示内容');
});

it('notice 桥事件按 kind=error 插入错误卡片（双端同步的统落点）', () => {
  const store = useAppStore();
  store.currentSessionName = 's1';
  store.messages.push({ role: 'user', content: '你好' } as never);

  store.handleBridgeEvent({
    type: 'notice',
    data: { message: '消息发送失败: x', kind: 'error', session_name: 's1' },
  } as any);

  const last = store.messages[store.messages.length - 1];
  expect(last.role).toBe('error');
  expect(last.content).toBe('消息发送失败: x');
});

it('notice 桥事件指向本端从未加载的会话时直接丢弃（不阻断历史回填）', () => {
  const store = useAppStore();
  store.currentSessionName = 's1';

  store.handleBridgeEvent({
    type: 'notice',
    data: { message: '别的会话的提示', kind: 'notice', session_name: 's2' },
  } as any);

  expect(store.messages).toHaveLength(0);
  // runtime 可能被创建但必须为空：非空会阻断打开 s2 时的数据库历史回填
  expect(store._getSessionRuntime('s2').messages).toHaveLength(0);
});

it('notice 桥事件写入已加载的非当前会话 runtime，切回可见', () => {
  const store = useAppStore();
  store.currentSessionName = 's1';
  store._getSessionRuntime('s2').messages.push({ role: 'user', content: '旧消息' } as never);

  store.handleBridgeEvent({
    type: 'notice',
    data: { message: '切换模型失败: x', kind: 'notice', session_name: 's2' },
  } as any);

  const s2Msgs = store._getSessionRuntime('s2').messages;
  expect(s2Msgs[s2Msgs.length - 1].role).toBe('notice');
  expect(s2Msgs[s2Msgs.length - 1].content).toBe('切换模型失败: x');
});

it('background_task_finished 按归属会话路由，不串到当前查看的会话', () => {
  const store = useAppStore();
  store.currentSessionName = 's1';
  store._getSessionRuntime('s2').messages.push({ role: 'user', content: '旧消息' } as never);

  store.handleBridgeEvent({
    type: 'background_task_finished',
    data: { task_id: 'e0c2c3be', command: 'npm run build', returncode: 129, session_name: 's2' },
  } as any);

  expect(store.messages).toHaveLength(0);
  const s2Msgs = store._getSessionRuntime('s2').messages;
  expect(s2Msgs[s2Msgs.length - 1].role).toBe('notice');
  expect(s2Msgs[s2Msgs.length - 1].content).toBe('后台任务 e0c2c3be 已结束（退出码 129）');
});

it('background_task_finished 缺 session_name（旧后端）回落当前会话', () => {
  const store = useAppStore();
  store.currentSessionName = 's1';
  store.messages.push({ role: 'user', content: '你好' } as never);

  store.handleBridgeEvent({
    type: 'background_task_finished',
    data: { task_id: 't1', command: 'x', returncode: 0 },
  } as any);

  const last = store.messages[store.messages.length - 1];
  expect(last.role).toBe('notice');
  expect(last.content).toBe('后台任务 t1 已完成');
});

it('background_subagent_terminal 按归属会话路由，不串到当前查看的会话', () => {
  const store = useAppStore();
  store.currentSessionName = 's1';
  store._getSessionRuntime('s2').messages.push({ role: 'user', content: '旧消息' } as never);

  store.handleBridgeEvent({
    type: 'background_subagent_terminal',
    data: { task_id: 'sub-1', session_name: 's2', status: 'completed', description: '调研', summary: '' },
  } as any);

  expect(store.messages).toHaveLength(0);
  const s2Msgs = store._getSessionRuntime('s2').messages;
  expect(s2Msgs[s2Msgs.length - 1].role).toBe('notice');
  expect(s2Msgs[s2Msgs.length - 1].content).toBe('后台子代理已完成：调研');
});

it('exportSession 成功时广播带导出路径的提示，缺路径时不带多余冒号', async () => {
  const postNotice = vi.fn(async () => ({ ok: true }));
  const exportSession = vi.fn()
    .mockResolvedValueOnce({ ok: true, path: 'C:\\Users\\x\\.ycode\\exports\\demo.html' })
    .mockResolvedValueOnce({ ok: true, path: '' });
  (window as any).pywebview = {
    api: { export_session: exportSession, post_notice: postNotice },
  };
  const store = useAppStore();
  store.currentSessionName = 's1';

  try {
    await store.exportSession('html');
    expect(exportSession).toHaveBeenCalledWith('html');
    expect(postNotice).toHaveBeenNthCalledWith(
      1,
      '导出成功: C:\\Users\\x\\.ycode\\exports\\demo.html',
      's1',
      'notice',
    );

    await store.exportSession('md');
    expect(postNotice).toHaveBeenNthCalledWith(2, '导出成功', 's1', 'notice');
  } finally {
    delete (window as any).pywebview;
  }
});
