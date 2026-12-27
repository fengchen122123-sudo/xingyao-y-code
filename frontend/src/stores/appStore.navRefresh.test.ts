import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, expect, it, vi } from 'vitest';
import { useAppStore } from './appStore';

beforeEach(() => {
  setActivePinia(createPinia());
  (window as any).pywebview = undefined;
});

const tick = () => new Promise(resolve => window.setTimeout(resolve, 30));

function apiWith(index: Record<string, Array<{ id: number; preview: string }>>) {
  return {
    get_session_nav_index: vi.fn(async (name: string) => {
      const list = index[name] || [];
      return { ok: true, items: list, total: list.length };
    }),
    switch_session: vi.fn(async () => ({
      ok: true,
      messages: [],
      history_has_more: false,
      history_oldest_id: null,
      is_global: true,
      workdir: 'GLOBAL',
    })),
    get_sessions: vi.fn(async () => ({ ok: true, groups: [] })),
    get_token_usage: vi.fn(async () => ({ ok: true })),
  };
}

it('turn_finish 后红点索引刷新，包含刚发出的最后一条消息', async () => {
  const store = useAppStore();
  store.initialized = true;
  store.currentSessionName = 'A';
  const index = { A: [{ id: 1, preview: '第一条' }] };
  (window as any).pywebview = { api: apiWith(index) };

  await store.refreshNavIndex();
  expect(store.navItems).toHaveLength(1);

  index.A = [...index.A, { id: 2, preview: '修改更新记录' }];
  store.handleBridgeEvent({ type: 'turn_finish', data: { session_name: 'A' } } as any);
  await tick();

  expect(store.navItems).toHaveLength(2);
  expect(store.navItems[1].preview).toBe('修改更新记录');
});

it('后台会话 turn_finish：不在该会话时，其自身红点索引也要刷新', async () => {
  const store = useAppStore();
  store.initialized = true;
  store.currentSessionName = 'A';
  const index: Record<string, Array<{ id: number; preview: string }>> = {
    A: [{ id: 1, preview: 'A1' }],
    B: [{ id: 11, preview: 'B1' }],
  };
  (window as any).pywebview = { api: apiWith(index) };
  await store.refreshNavIndex();

  const rtB = (store as any)._getSessionRuntime('B');
  rtB.navItems = [{ id: 11, preview: 'B1' }];
  rtB.messages = [{ role: 'user', content: 'B 的历史' }];
  index.B = [...index.B, { id: 12, preview: 'B 的最后一条' }];

  store.handleBridgeEvent({ type: 'turn_finish', data: { session_name: 'B' } } as any);
  await tick();

  expect(rtB.navItems).toHaveLength(2);
  expect(store.navItems).toHaveLength(1);
});

it('切回已有内存缓存的会话时，红点索引也要刷新（避免缺最后一条）', async () => {
  const store = useAppStore();
  store.initialized = true;
  const index: Record<string, Array<{ id: number; preview: string }>> = {
    A: [{ id: 1, preview: 'A1' }],
    B: [{ id: 11, preview: 'B1' }],
  };
  (window as any).pywebview = { api: apiWith(index) };

  store.currentSessionName = 'A';
  store.messages = [{ role: 'user', content: 'A 的历史' }] as any;
  const rtA = (store as any)._getSessionRuntime('A');
  rtA.messages = store.messages;
  rtA.navItems = [{ id: 1, preview: 'A1' }];

  await store.switchSession('B');
  index.A = [...index.A, { id: 2, preview: 'A 的最后一条' }];
  await store.switchSession('A');
  await tick();

  expect(store.navItems).toHaveLength(2);
  expect(store.navItems[1].preview).toBe('A 的最后一条');
});

it('turn_cancelled 后红点索引也应刷新（新消息已落库）', async () => {
  const store = useAppStore();
  store.initialized = true;
  store.currentSessionName = 'A';
  const index = { A: [{ id: 1, preview: '第一条' }] };
  (window as any).pywebview = { api: apiWith(index) };

  await store.refreshNavIndex();
  index.A = [...index.A, { id: 2, preview: '被取消的提问' }];
  store.handleBridgeEvent({ type: 'turn_cancelled', data: { session_name: 'A' } } as any);
  await tick();

  expect(store.navItems).toHaveLength(2);
});

it('turn_error 后红点索引也应刷新（新消息已落库）', async () => {
  const store = useAppStore();
  store.initialized = true;
  store.currentSessionName = 'A';
  const index = { A: [{ id: 1, preview: '第一条' }] };
  (window as any).pywebview = { api: apiWith(index) };

  await store.refreshNavIndex();
  index.A = [...index.A, { id: 2, preview: '报错前的提问' }];
  store.handleBridgeEvent({ type: 'turn_error', data: { session_name: 'A', message: 'boom' } } as any);
  await tick();

  expect(store.navItems).toHaveLength(2);
});

it('turn_start 到达后（回合仍在运行中）立即更新红点导航，末颗红点指向最新输入', async () => {
  const store = useAppStore();
  store.initialized = true;
  store.currentSessionName = 'A';
  const index = { A: [{ id: 1, preview: '支付完成了' }] };
  (window as any).pywebview = { api: apiWith(index) };

  await store.refreshNavIndex();
  expect(store.navItems).toEqual([{ id: 1, preview: '支付完成了' }]);

  // 模拟用户发送新消息并进入长耗时执行（尚未 turn_finish）
  index.A = [
    { id: 1, preview: '支付完成了' },
    { id: 2, preview: '我这有个topwin项目，帮我配置一下' },
  ];
  store.handleBridgeEvent({
    type: 'turn_start',
    data: {
      session_name: 'A',
      user_text: '我这有个topwin项目，帮我配置一下',
      display_text: '我这有个topwin项目，帮我配置一下',
      user_msg_id: 2,
    },
  } as any);

  // 乐观更新立即生效（无需等异步 RPC 或 turn_finish）
  expect(store.navItems).toHaveLength(2);
  expect(store.navItems[1]).toEqual({ id: 2, preview: '我这有个topwin项目，帮我配置一下' });

  await tick();
  expect(store.navItems).toHaveLength(2);
  expect(store.navItems[1].preview).toBe('我这有个topwin项目，帮我配置一下');
});

it('turn_start 晚于早先在途 refreshNavIndex 时，旧响应不得回滚新追加的末颗红点', async () => {
  const store = useAppStore();
  store.initialized = true;
  store.currentSessionName = 'A';

  let resolveOld: ((v: any) => void) | null = null;
  let callCount = 0;
  (window as any).pywebview = {
    api: {
      get_session_nav_index: vi.fn(() => {
        callCount += 1;
        if (callCount === 1) {
          return new Promise(resolve => { resolveOld = resolve; });
        }
        return Promise.resolve({
          ok: true,
          items: [
            { id: 1, preview: '支付完成了' },
            { id: 2, preview: '我这有个topwin项目' },
          ],
          total: 2,
        });
      }),
    },
  };

  store.navItems = [{ id: 1, preview: '支付完成了' }];
  const oldReq = store.refreshNavIndex('A');

  store.handleBridgeEvent({
    type: 'turn_start',
    data: {
      session_name: 'A',
      user_text: '我这有个topwin项目',
      display_text: '我这有个topwin项目',
      user_msg_id: 2,
    },
  } as any);
  await tick();

  // 早先的旧请求迟到返回（只含 1 条），必须被序号守卫丢弃
  resolveOld!({ ok: true, items: [{ id: 1, preview: '支付完成了' }], total: 1 });
  await oldReq;

  expect(store.navItems).toHaveLength(2);
  expect(store.navItems[1]).toEqual({ id: 2, preview: '我这有个topwin项目' });
});

it('内部自动汇总 turn_start 不应写入红点导航', () => {
  const store = useAppStore();
  store.initialized = true;
  store.currentSessionName = 'A';
  store.navItems = [{ id: 1, preview: '支付完成了' }];

  store.handleBridgeEvent({
    type: 'turn_start',
    data: {
      session_name: 'A',
      user_text: '请汇总后台任务',
      display_text: '汇总后台子代理任务结果',
      internal: 'bg_summary',
      user_msg_id: 2,
    },
  } as any);

  expect(store.navItems).toEqual([{ id: 1, preview: '支付完成了' }]);
});

