import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, expect, it, vi } from 'vitest';
import { useAppStore } from './appStore';

beforeEach(() => {
  setActivePinia(createPinia());
  (window as any).pywebview = {
    api: {
      switch_session: vi.fn().mockResolvedValue({ messages: [], is_global: true }),
    },
  };
});

it('ensureBrowserTab 首次创建一个标签并成为活动标签，重复调用不重复建', () => {
  const store = useAppStore();
  const id = store.ensureBrowserTab();
  expect(store.browserTabs.map(t => t.id)).toEqual([id]);
  expect(store.browserActiveTabId).toBe(id);
  expect(store.ensureBrowserTab()).toBe(id);
  expect(store.browserTabs).toHaveLength(1);
});

it('newBrowserTab 追加并激活标签，同时确保右栏浏览器页签打开', () => {
  const store = useAppStore();
  store.rightPanelCollapsed = true;
  const first = store.ensureBrowserTab();
  const second = store.newBrowserTab();
  expect(second).not.toBe(first);
  expect(store.browserTabs.map(t => t.id)).toEqual([first, second]);
  expect(store.browserActiveTabId).toBe(second);
  expect(store.rightPanelTabs).toContain('browser');
  expect(store.rightPanelActiveTab).toBe('browser');
  expect(store.rightPanelCollapsed).toBe(false);
});

it('activateBrowserTab 只接受存在标签；closeBrowserTab 优先切邻居并通知桥', () => {
  const api = (window as any).pywebview.api;
  api.browser_pane_tab_close = vi.fn().mockResolvedValue({ ok: true });
  const store = useAppStore();
  const a = store.ensureBrowserTab();
  const b = store.newBrowserTab();
  const c = store.newBrowserTab();

  store.activateBrowserTab(a);
  store.activateBrowserTab('missing-tab');
  expect(store.browserActiveTabId).toBe(a);

  store.closeBrowserTab(b);
  expect(api.browser_pane_tab_close).toHaveBeenCalledWith(b, store.currentSessionName);
  expect(store.browserTabs.map(t => t.id)).toEqual([a, c]);

  // 关闭活动标签 → 切到右邻居（越界时取最后一个）
  store.activateBrowserTab(c);
  store.closeBrowserTab(c);
  expect(store.browserActiveTabId).toBe(a);

  // 关闭最后一个标签 → 自动补一个空白新标签（不继承已关闭页面的地址）
  store.embeddedBrowser.url = 'https://last.example.com';
  store.closeBrowserTab(a);
  expect(store.browserTabs).toHaveLength(1);
  expect(store.browserTabs[0].id).not.toBe(a);
  expect(store.browserTabs[0].url).toBe('');
  expect(store.embeddedBrowser.url).toBe('');
  expect(store.browserActiveTabId).toBe(store.browserTabs[0].id);
});

it('applyEmbeddedBrowserState 按 tabs 摘要刷新标签；非活动标签状态不污染活动地址栏', () => {
  const store = useAppStore();
  const a = store.ensureBrowserTab();
  const b = store.newBrowserTab();
  store.activateBrowserTab(a);
  store.embeddedBrowser.url = 'https://a.example.com';

  store.handleBridgeEvent({
    type: 'embedded_browser',
    data: {
      session_name: store.currentSessionName,
      tab_id: a,
      url: 'https://a.example.com/page',
      title: 'A 页面',
      tabs: [
        { tab_id: a, url: 'https://a.example.com/page', title: 'A 页面' },
        { tab_id: b, url: 'https://b.example.com/', title: 'B 页面' },
      ],
    },
  } as any);
  expect(store.embeddedBrowser.url).toBe('https://a.example.com/page');
  expect(store.embeddedBrowser.title).toBe('A 页面');
  expect(store.browserTabs.find(t => t.id === b)?.title).toBe('B 页面');

  // 非活动标签（b）的导航事件只更新 b 的摘要，不改活动标签地址栏
  store.handleBridgeEvent({
    type: 'embedded_browser',
    data: {
      session_name: store.currentSessionName,
      tab_id: b,
      url: 'https://b.example.com/next',
      title: 'B 新标题',
    },
  } as any);
  expect(store.embeddedBrowser.url).toBe('https://a.example.com/page');
  expect(store.browserTabs.find(t => t.id === b)?.url).toBe('https://b.example.com/next');
  expect(store.browserTabs.find(t => t.id === b)?.title).toBe('B 新标题');
});

it('切换会话时各自浏览器标签集互不串扰，切回后恢复', async () => {
  const store = useAppStore();
  await store.switchSession('A');
  store.ensureBrowserTab();
  const tabA = store.browserActiveTabId;
  store.embeddedBrowser.url = 'https://a.example.com';
  store.browserTabs[0].url = 'https://a.example.com';

  await store.switchSession('B');
  expect(store.browserTabs).toEqual([]);
  store.ensureBrowserTab();
  const tabB = store.browserActiveTabId;
  expect(tabB).not.toBe(tabA);
  store.embeddedBrowser.url = 'https://b.example.com';
  store.browserTabs[0].url = 'https://b.example.com';

  await store.switchSession('A');
  expect(store.browserTabs.map(t => t.id)).toEqual([tabA]);
  expect(store.browserActiveTabId).toBe(tabA);
  expect(store.embeddedBrowser.url).toBe('https://a.example.com');

  await store.switchSession('B');
  expect(store.browserTabs.map(t => t.id)).toEqual([tabB]);
  expect(store.embeddedBrowser.url).toBe('https://b.example.com');
});
