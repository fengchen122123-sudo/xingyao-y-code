import { mount, flushPromises } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import MessageBubble from './MessageBubble.vue';
import { useAppStore, type ChatMessage } from '../stores/appStore';
import type { ToolExecutionCall } from '../utils/toolTrace';


const finishedCommandCall = (id: string): ToolExecutionCall => ({
  id, name: 'execute_command', label: '运行命令 npm test',
  display: {
    category: 'command', action: '运行命令', target: 'npm test', command: 'npm test',
    metrics: {}, error_summary: '', is_skill: false,
  },
  result: { ok: true, summary: '完成', result: 'ok', duration_ms: 100 },
});

function assistantMessage(overrides: Partial<ChatMessage> = {}): ChatMessage {
  return {
    role: 'assistant',
    content: '',
    reasoning_content: '',
    tool_calls: [],
    legacy_diffs: [],
    execution_state: 'completed',
    ...overrides,
  };
}

beforeEach(() => setActivePinia(createPinia()));

describe('MessageBubble', () => {
  it('renders notice messages as a hint card instead of an error card', () => {
    const wrapper = mount(MessageBubble, {
      props: { msg: { role: 'notice', content: '已切换活动模型: k3-256k' } },
    });

    expect(wrapper.get('.notice-card').text()).toContain('提示');
    expect(wrapper.get('.notice-card').text()).toContain('已切换活动模型: k3-256k');
    expect(wrapper.find('.error-card').exists()).toBe(false);
  });

  it('不渲染附件备注行（GUI 只保留文字与图片，备注仅在 CLI 显示）', () => {
    const wrapper = mount(MessageBubble, {
      props: {
        msg: {
          role: 'user',
          content: '请分析图片',
          attachment_notes: ['🖼️ 已附加图片: sample.png（压缩后 320KB）'],
        },
      },
    });

    expect(wrapper.find('.attachment-notes').exists()).toBe(false);
    expect(wrapper.text()).not.toContain('已附加图片');
    expect(wrapper.text()).toContain('请分析图片');
    wrapper.unmount();
  });

  it('orders thinking block, execution trace, then markdown answer', () => {
    const msg = assistantMessage({
      reasoning_content: '先想想怎么做',
      content: '最终答案',
      tool_calls: [finishedCommandCall('c1')],
      execution_state: 'completed',
    });
    const wrapper = mount(MessageBubble, { props: { msg } });

    const think = wrapper.get('.think-block').element;
    const trace = wrapper.get('.exec-trace').element;
    const md = wrapper.get('.md-body').element;
    expect(think.compareDocumentPosition(md) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(md.compareDocumentPosition(trace) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(wrapper.get('.md-body').text()).toContain('最终答案');
    wrapper.unmount();
  });

  it('hides the empty working line after the first tool call arrives', async () => {
    const store = useAppStore();
    store.messages.push(assistantMessage({ execution_state: 'running' }));
    store.running = true;
    const msg = store.messages[store.messages.length - 1];
    const wrapper = mount(MessageBubble, { props: { msg } });
    expect(wrapper.find('.working-line').exists()).toBe(true);

    msg.tool_calls!.push({
      id: 'c1', name: 'execute_command', label: '运行命令 npm test',
      started_at_ms: Date.now(),
    });
    await wrapper.vm.$nextTick();
    expect(wrapper.find('.working-line').exists()).toBe(false);
    wrapper.unmount();
  });

  it('renders no legacy tool-card or standalone diff-list', () => {
    const msg = assistantMessage({
      tool_calls: [{
        ...finishedCommandCall('c1'),
        diff: { file_path: 'a.py', diff_text: '--- a.py\n+++ a.py\n-old\n+new' },
      }],
      legacy_diffs: [{ file_path: 'old.py', diff_text: '--- old.py\n+++ old.py\n-x\n+y' }],
      execution_state: 'completed',
    });
    const wrapper = mount(MessageBubble, { props: { msg } });

    expect(wrapper.find('.tool-card').exists()).toBe(false);
    expect(wrapper.find('.diff-list').exists()).toBe(false);
    const trace = wrapper.get('.exec-trace');
    expect(trace.text()).toContain('运行');
    expect(trace.text()).toContain('变更');
    expect(trace.text()).toContain('old.py');
    wrapper.unmount();
  });

  it('用户消息下方操作栏有复制按钮，点击复制消息文本', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });

    const wrapper = mount(MessageBubble, {
      props: { msg: { role: 'user', content: '帮我查一下库存' } },
    });

    const btn = wrapper.find('[data-test="user-copy-btn"]');
    expect(btn.exists()).toBe(true);
    await btn.trigger('click');
    await flushPromises();
    expect(writeText).toHaveBeenCalledWith('帮我查一下库存');
    wrapper.unmount();
  });

  it('纯图片消息（无文本）不显示复制按钮', () => {
    const wrapper = mount(MessageBubble, {
      props: { msg: { role: 'user', images: ['data:image/png;base64,xxx'] } },
    });
    expect(wrapper.find('[data-test="user-copy-btn"]').exists()).toBe(false);
    wrapper.unmount();
  });

  it('点击本地文件链接用绝对路径打开内嵌预览', async () => {
    const store = useAppStore();
    store.workdir = 'D:\\proj';
    const readFilePreview = vi.fn().mockResolvedValue({ ok: true, content: 'hello', truncated: false, path: 'D:\\proj\\docs\\foo.md' });
    (window as any).pywebview = { api: { read_file_preview: readFilePreview } };

    const wrapper = mount(MessageBubble, {
      props: { msg: assistantMessage({ content: '见 docs/foo.md 文件' }) },
    });

    const link = wrapper.find('a[data-file-link]');
    expect(link.exists()).toBe(true);
    await link.trigger('click');
    await flushPromises();

    expect(readFilePreview).toHaveBeenCalledWith('D:\\proj\\docs\\foo.md');
    wrapper.unmount();
    delete (window as any).pywebview;
  });

  it('相对路径且未绑定工作目录时提示，不发起预览', async () => {
    const store = useAppStore();
    store.workdir = '';
    const readFilePreview = vi.fn();
    (window as any).pywebview = { api: { read_file_preview: readFilePreview } };
    const notify = vi.spyOn(store, 'notifyModal').mockImplementation(() => {});

    const wrapper = mount(MessageBubble, {
      props: { msg: assistantMessage({ content: 'docs/foo.md' }) },
    });

    await wrapper.find('a[data-file-link]').trigger('click');
    await flushPromises();

    expect(notify).toHaveBeenCalled();
    expect(readFilePreview).not.toHaveBeenCalled();
    wrapper.unmount();
    delete (window as any).pywebview;
  });

  it('目录与不存在的路径链接降级为纯文本，真实文件保持链接', async () => {
    const store = useAppStore();
    store.workdir = 'D:\\proj';
    // 组件可能因 immediate watcher + ref 变化多次触发、且只传未缓存的子集，
    // mock 必须按路径语义返回而不是依赖数组顺序
    vi.spyOn(store, 'checkPathsKind').mockImplementation(async (paths: string[]) =>
      paths.map(p => ({
        path: p,
        kind: p.endsWith('dist') ? 'dir' as const : p.endsWith('gone.md') ? 'missing' as const : 'file' as const,
      })),
    );

    const wrapper = mount(MessageBubble, {
      props: { msg: assistantMessage({ content: '目录 D:\\proj\\dist，文件 D:\\proj\\ok.md，缺失 D:\\proj\\gone.md' }) },
    });
    await flushPromises();


    const links = wrapper.findAll('a[data-file-link]');
    expect(links.length).toBe(1);
    expect(links[0].text()).toBe('D:\\proj\\ok.md');
    const text = wrapper.get('.md-body').text();
    expect(text).toContain('D:\\proj\\dist');
    expect(text).toContain('D:\\proj\\gone.md');
    wrapper.unmount();
  });

  it('路径类型校验失败时保留链接原样', async () => {
    const store = useAppStore();
    store.workdir = 'D:\\proj';
    vi.spyOn(store, 'checkPathsKind').mockRejectedValue(new Error('api down'));

    const wrapper = mount(MessageBubble, {
      props: { msg: assistantMessage({ content: '见 D:\\proj\\docs\\foo.md 文件' }) },
    });
    await flushPromises();

    expect(wrapper.findAll('a[data-file-link]').length).toBe(1);
    wrapper.unmount();
  });

  it('点击 mermaid 图打开灯箱：参数为单元素 data URL 数组', async () => {
    const store = useAppStore();
    const open = vi.spyOn(store, 'openLightbox');
    const wrapper = mount(MessageBubble, {
      props: { msg: assistantMessage({ content: '下面是流程图' }) },
    });

    const holder = document.createElement('div');
    holder.className = 'mermaid-svg';
    holder.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" width="10"><text>节点</text></svg>';
    wrapper.get('.md-body').element.appendChild(holder);

    holder.querySelector('text')!.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await wrapper.vm.$nextTick();

    expect(open).toHaveBeenCalledTimes(1);
    const [images, index] = open.mock.calls[0];
    expect(index).toBe(0);
    expect(images).toHaveLength(1);
    expect(images[0]).toBe(holder.innerHTML);
    expect(images[0]).toMatch(/^\s*<svg/);
    wrapper.unmount();
  });

  it('点击空的 mermaid 容器不进灯箱', async () => {
    const store = useAppStore();
    const open = vi.spyOn(store, 'openLightbox');
    const wrapper = mount(MessageBubble, {
      props: { msg: assistantMessage({ content: '下面是流程图' }) },
    });

    const holder = document.createElement('div');
    holder.className = 'mermaid-svg';
    wrapper.get('.md-body').element.appendChild(holder);

    holder.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await wrapper.vm.$nextTick();

    expect(open).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('渲染完成后的指标栏及悬停提示', () => {
    const msg = assistantMessage({
      content: '回答内容',
      metrics: {
        duration_s: 2.34,
        ttft_ms: 120,
        output_duration_s: 2.22,
        token_speed: 58.2,
        completion_tokens: 142,
      },
      execution_state: 'completed',
    });
    const wrapper = mount(MessageBubble, { props: { msg } });

    const metricsBar = wrapper.find('.msg-metrics-bar');
    expect(metricsBar.exists()).toBe(true);
    expect(metricsBar.text()).toContain('2.3s');
    expect(metricsBar.text()).toContain('58.2 t/s');
    expect(metricsBar.text()).toContain('142 tokens');

    const title = metricsBar.attributes('title');
    expect(title).toContain('首字延迟: 120ms');
    expect(title).toContain('生成耗时: 2.22s');
    expect(title).toContain('平均速度: 58.2 t/s');
    expect(title).toContain('输出: 142 tokens');
    wrapper.unmount();
  });

  it('showMetrics 为 false 时隐藏底部性能指标栏', () => {
    const wrapper = mount(MessageBubble, {
      props: {
        msg: assistantMessage({
          content: '中间子步骤',
          metrics: { duration_s: 2.34, token_speed: 58.2, completion_tokens: 142 },
        }),
        showMetrics: false,
      },
    });

    expect(wrapper.find('.msg-metrics-bar').exists()).toBe(false);
    wrapper.unmount();
  });

  it('流式生成中显示实时速度胶囊', async () => {
    const store = useAppStore();
    store.running = true;
    store.streamingSpeed = 45.6;

    const msg = assistantMessage({
      content: '生成中...',
      execution_state: 'running',
    });
    store.messages.push(msg);
    const wrapper = mount(MessageBubble, { props: { msg } });

    const pill = wrapper.find('.streaming-speed-pill');
    expect(pill.exists()).toBe(true);
    expect(pill.text()).toContain('45.6 t/s');

    store.running = false;
    await wrapper.vm.$nextTick();
    expect(wrapper.find('.streaming-speed-pill').exists()).toBe(false);
    wrapper.unmount();
  });

  it('点击图片"另存为"按钮调用桥接，成功后按钮显示已保存', async () => {
    const store = useAppStore();
    const saveMediaImage = vi
      .spyOn(store, 'saveMediaImage')
      .mockResolvedValue({ ok: true, path: 'D:/tmp/qr.png' });
    const msg = assistantMessage({
      content: '![微信群二维码](a.png)',
      media: [{ ordinal: 0, kind: 'image', url: 'http://127.0.0.1:1/m/a.png?t=k', caption: '微信群二维码' }],
    });
    const wrapper = mount(MessageBubble, { props: { msg } });
    await flushPromises();

    const btn = wrapper.get('button.md-img-save');
    await btn.trigger('click');
    await flushPromises();

    expect(saveMediaImage).toHaveBeenCalledWith('http://127.0.0.1:1/m/a.png?t=k', '微信群二维码');
    expect(btn.classes()).toContain('saved');
    expect(btn.text()).toContain('已保存');
    wrapper.unmount();
  });

  it('用户取消另存为时不报错也不提示失败', async () => {
    const store = useAppStore();
    const notifyChat = vi.spyOn(store, 'notifyChat').mockImplementation(() => {});
    vi.spyOn(store, 'saveMediaImage').mockResolvedValue({ ok: false, cancelled: true, msg: '已取消保存' });
    const msg = assistantMessage({
      content: '![图](a.png)',
      media: [{ ordinal: 0, kind: 'image', url: 'http://127.0.0.1:1/m/a.png?t=k', caption: '图' }],
    });
    const wrapper = mount(MessageBubble, { props: { msg } });
    await flushPromises();

    const btn = wrapper.get('button.md-img-save');
    await btn.trigger('click');
    await flushPromises();

    expect(btn.classes()).not.toContain('save-failed');
    expect(btn.text()).toContain('另存为');
    expect(notifyChat).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it('另存为失败时按钮提示失败并弹出说明', async () => {
    const store = useAppStore();
    const notifyChat = vi.spyOn(store, 'notifyChat').mockImplementation(() => {});
    vi.spyOn(store, 'saveMediaImage').mockResolvedValue({ ok: false, msg: '该图片不在本地媒体仓库中，无法另存' });
    const msg = assistantMessage({
      content: '![图](a.png)',
      media: [{ ordinal: 0, kind: 'image', url: 'http://127.0.0.1:1/m/a.png?t=k', caption: '图' }],
    });
    const wrapper = mount(MessageBubble, { props: { msg } });
    await flushPromises();

    const btn = wrapper.get('button.md-img-save');
    await btn.trigger('click');
    await flushPromises();

    expect(btn.classes()).toContain('save-failed');
    expect(notifyChat).toHaveBeenCalled();
    wrapper.unmount();
  });
});

describe('MessageBubble 文件链接点击分流', () => {
  function mountWithContent(content: string) {
    const store = useAppStore();
    const panelCalls: string[] = [];
    const previewCalls: string[] = [];
    store.openInRightPanel = (async (p: string) => { panelCalls.push(p); }) as any;
    store.openFilePreview = (async (p: string) => { previewCalls.push(p); }) as any;
    const msg = assistantMessage({ content });
    return { wrapper: mount(MessageBubble, { props: { msg } }), panelCalls, previewCalls };
  }

  it('正文里的 html 路径点击走右栏内嵌浏览器（不再是源码预览弹窗）', async () => {
    const { wrapper, panelCalls, previewCalls } = mountWithContent('看这个 D:\\proj\\index.html');
    await flushPromises();

    await wrapper.get('a[data-file-link]').trigger('click');

    expect(panelCalls).toEqual(['D:\\proj\\index.html']);
    expect(previewCalls).toEqual([]);
    wrapper.unmount();
  });

  it('正文里的 pdf / md 路径同样走右栏', async () => {
    const pdf = mountWithContent('看这个 D:\\proj\\doc.pdf');
    await flushPromises();
    await pdf.wrapper.get('a[data-file-link]').trigger('click');
    expect(pdf.panelCalls).toEqual(['D:\\proj\\doc.pdf']);
    pdf.wrapper.unmount();

    const md = mountWithContent('看这个 D:\\proj\\readme.md');
    await flushPromises();
    await md.wrapper.get('a[data-file-link]').trigger('click');
    expect(md.panelCalls).toEqual(['D:\\proj\\readme.md']);
    md.wrapper.unmount();
  });

  it('正文里的其它文件路径点击仍走源码预览弹窗', async () => {
    const { wrapper, panelCalls, previewCalls } = mountWithContent('看这个 D:\\proj\\app.py');
    await flushPromises();

    await wrapper.get('a[data-file-link]').trigger('click');

    expect(previewCalls).toEqual(['D:\\proj\\app.py']);
    expect(panelCalls).toEqual([]);
    wrapper.unmount();
  });
});

describe('MessageBubble 思考块折叠态实时预览', () => {
  function mountStreaming(reasoning: string) {
    const store = useAppStore();
    store.running = true;
    store.showThinking = false;
    store.messages.push(assistantMessage({ reasoning_content: reasoning, execution_state: 'running' }));
    const msg = store.messages[store.messages.length - 1];
    return { wrapper: mount(MessageBubble, { props: { msg } }), store };
  }

  it('折叠态标题行显示正在输出的当前行，而不是固定的“思考过程”', () => {
    const { wrapper } = mountStreaming('先分析结构\n\n然后确认渲染细节');

    const head = wrapper.get('.think-block .fold-head');
    expect(head.find('[data-test="think-live-line"]').exists()).toBe(true);
    expect(head.text()).toContain('然后确认渲染细节');
    expect(head.text()).not.toContain('思考过程');
    expect(wrapper.get('.tk-cnt').isVisible()).toBe(false);
    wrapper.unmount();
  });

  it('标题行去掉行首 markdown 标记，只留纯文本', () => {
    const { wrapper } = mountStreaming('先分析结构\n- **确认** 分支覆盖');
    expect(wrapper.get('.think-block .tk-live-text').text()).toBe('确认 分支覆盖');
    wrapper.unmount();
  });

  it('展开后标题切为「思考 · 耗时」并显示全文，再折叠回到实时行', async () => {
    const { wrapper } = mountStreaming('先分析结构\n然后确认渲染细节');
    const head = wrapper.get('.think-block .fold-head');

    await head.trigger('click');
    expect(wrapper.get('.think-block .tk-label').text()).toMatch(/^思考/);
    expect(wrapper.find('.think-block [data-test="think-live-line"]').exists()).toBe(false);
    expect(wrapper.get('.tk-cnt').text()).toContain('先分析结构');

    await head.trigger('click');
    expect(wrapper.get('.think-block .tk-live-text').text()).toBe('然后确认渲染细节');
    wrapper.unmount();
  });

  it('生成结束后标签退回「思考」并带走流式摘要', async () => {
    const { wrapper, store } = mountStreaming('先分析结构\n然后确认渲染细节');
    expect(wrapper.get('.think-block .tk-live-text').text()).toBe('然后确认渲染细节');
    expect(wrapper.get('.think-block .tk-label').text()).toBe('正在思考');

    store.running = false;
    await wrapper.vm.$nextTick();
    expect(wrapper.get('.think-block .tk-label').text()).toMatch(/^思考/);
    expect(wrapper.find('.think-block [data-test="think-live-line"]').exists()).toBe(false);
    wrapper.unmount();
  });
});

describe('MessageBubble QQ2009 用户昵称行', () => {
  it('默认主题（未设置 guiTheme）下用户消息不渲染 QQ2009 昵称行', () => {
    const store = useAppStore();
    expect(store.guiTheme).toBeNull();

    const wrapper = mount(MessageBubble, {
      props: { msg: { role: 'user', content: '帮你查一下库存' } },
    });

    expect(wrapper.find('.qq09-msg-sender').exists()).toBe(false);
    wrapper.unmount();
  });

  it('QQ2009 主题激活时用户消息渲染「木偶」昵称行', () => {
    const store = useAppStore();
    // 门控只读主题 id，其余字段与本用例无关，故用最小对象占位（不构造完整 GuiTheme）
    store.guiTheme = { id: 'builtin.qq2009' } as any;

    const wrapper = mount(MessageBubble, {
      props: { msg: { role: 'user', content: '帮你查一下库存' } },
    });

    const sender = wrapper.get('.qq09-msg-sender');
    expect(sender.get('.qq09-sender-name').text()).toBe('木偶');
    expect(wrapper.get('.msg-user').html()).toContain('qq09-msg-sender');
    wrapper.unmount();
  });

  it('助手消息在任何主题下都不渲染 QQ2009 昵称行', () => {
    const store = useAppStore();
    const msg = assistantMessage({ content: '回复内容' });

    const defaultTheme = mount(MessageBubble, { props: { msg } });
    expect(defaultTheme.find('.qq09-msg-sender').exists()).toBe(false);
    defaultTheme.unmount();

    store.guiTheme = { id: 'builtin.qq2009' } as any;
    const qq09Theme = mount(MessageBubble, { props: { msg } });
    expect(qq09Theme.find('.qq09-msg-sender').exists()).toBe(false);
    qq09Theme.unmount();
  });
});

describe('MessageBubble 登录过期入口', () => {
  it('助手消息上的登录失效错误旁出现「重新登录」按钮，点击拉起登录窗', async () => {
    const store = useAppStore();
    const wrapper = mount(MessageBubble, {
      props: {
        msg: assistantMessage({
          execution_state: 'error',
          error_note: '基元律动登录已失效，请重新登录后再使用该模型',
        }),
      },
    });

    const btn = wrapper.get('[data-test="login-again-btn"]');
    expect(btn.text()).toContain('重新登录');
    await btn.trigger('click');
    expect(store.trLoginModal.show).toBe(true);
    wrapper.unmount();
  });

  it('独立运行错误卡片里的登录过期同样给按钮', async () => {
    const store = useAppStore();
    const wrapper = mount(MessageBubble, {
      props: { msg: { role: 'error', content: '登录已过期，请重新登录' } },
    });

    await wrapper.get('[data-test="login-again-btn"]').trigger('click');
    expect(store.trLoginModal.show).toBe(true);
    wrapper.unmount();
  });

  it('非登录类错误不出现该按钮', () => {
    const wrapper = mount(MessageBubble, {
      props: { msg: { role: 'error', content: '余额不足' } },
    });
    expect(wrapper.find('[data-test="login-again-btn"]').exists()).toBe(false);
    wrapper.unmount();
  });
});

describe('MessageBubble 导出目录入口', () => {
  it('导出成功提示显示「打开目录」按钮，点击通过桥定位到导出文件', async () => {
    const reveal = vi.fn().mockResolvedValue({ ok: true });
    (window as any).pywebview = { api: { reveal_in_explorer: reveal } };
    const exportPath = 'C:\\Users\\冯晨昊\\.ycode\\exports\\会话_20261122.html';

    const wrapper = mount(MessageBubble, {
      props: { msg: { role: 'notice', content: `导出成功: ${exportPath}` } },
    });

    try {
      const btn = wrapper.get('[data-test="notice-open-export-dir"]');
      expect(btn.text()).toContain('打开目录');
      await btn.trigger('click');
      await flushPromises();
      expect(reveal).toHaveBeenCalledTimes(1);
      expect(reveal).toHaveBeenCalledWith(exportPath);
    } finally {
      wrapper.unmount();
      delete (window as any).pywebview;
    }
  });

  it('旧后端缺少 reveal_in_explorer 时回退打开导出目录', async () => {
    const openFolder = vi.fn().mockResolvedValue({ ok: true });
    (window as any).pywebview = { api: { open_folder_in_explorer: openFolder } };
    const exportPath = 'C:\\Users\\冯晨昊\\.ycode\\exports\\会话_20261122.md';

    const wrapper = mount(MessageBubble, {
      props: { msg: { role: 'notice', content: `导出成功: ${exportPath}` } },
    });

    try {
      await wrapper.get('[data-test="notice-open-export-dir"]').trigger('click');
      await flushPromises();
      expect(openFolder).toHaveBeenCalledTimes(1);
      expect(openFolder).toHaveBeenCalledWith('C:\\Users\\冯晨昊\\.ycode\\exports');
    } finally {
      wrapper.unmount();
      delete (window as any).pywebview;
    }
  });

  it('普通提示、导出失败或空路径的导出成功提示不显示按钮', () => {
    for (const content of [
      '已切换活动模型: k3-256k',
      '导出失败: 磁盘空间不足',
      '导出成功',
      '导出成功:   ',
    ]) {
      const wrapper = mount(MessageBubble, {
        props: { msg: { role: 'notice', content } },
      });
      expect(wrapper.find('[data-test="notice-open-export-dir"]').exists()).toBe(false);
      wrapper.unmount();
    }
  });

  it('远端非本机回环宿主访问时不显示打开目录按钮', () => {
    const origLocation = window.location;
    Object.defineProperty(window, 'location', {
      value: { ...origLocation, hostname: '192.168.1.50' },
      configurable: true,
    });
    const wrapper = mount(MessageBubble, {
      props: { msg: { role: 'notice', content: '导出成功: C:\\Users\\x\\.ycode\\exports\\a.html' } },
    });
    try {
      expect(wrapper.find('[data-test="notice-open-export-dir"]').exists()).toBe(false);
    } finally {
      wrapper.unmount();
      Object.defineProperty(window, 'location', { value: origLocation, configurable: true });
    }
  });

  it('纯文件用户消息渲染独立文件卡片而不渲染空文本气泡，点击可打开预览', async () => {
    const store = useAppStore();
    const previewSpy = vi.spyOn(store, 'openFilePreview').mockResolvedValue();
    const wrapper = mount(MessageBubble, {
      props: {
        msg: {
          role: 'user',
          content: '',
          attachments: [
            { path: 'E:/fch/Y-code_tui/verify_ycode.bat', name: 'verify_ycode.bat', ext: 'bat', size: 2734 },
          ],
        },
      },
    });

    expect(wrapper.find('.user-bubble').exists()).toBe(false);
    const card = wrapper.get('[data-test="user-file-card"]');
    expect(card.get('.uf-name').text()).toBe('verify_ycode.bat');
    expect(card.get('.uf-ext').text()).toBe('BAT');
    expect(card.get('.uf-dot').text()).toBe('·');
    expect(card.get('.uf-size').text()).toBe('2.67 KB');
    expect(card.classes()).toContain('clickable');
    expect(card.find('[data-test="user-file-truncated"]').exists()).toBe(false);

    await card.trigger('click');
    expect(previewSpy).toHaveBeenCalledWith('E:/fch/Y-code_tui/verify_ycode.bat');
    wrapper.unmount();
  });

  it('带正文和文件的用户消息同时展示文件卡片与文本气泡', () => {
    const wrapper = mount(MessageBubble, {
      props: {
        msg: {
          role: 'user',
          content: '帮我看一下这个脚本',
          attachments: [
            { path: 'E:/fch/Y-code_tui/verify_ycode.bat', name: 'verify_ycode.bat', ext: 'bat', size: 2734 },
          ],
        },
      },
    });

    expect(wrapper.find('[data-test="user-files"]').exists()).toBe(true);
    expect(wrapper.get('[data-test="user-file-card"] .uf-name').text()).toBe('verify_ycode.bat');
    expect(wrapper.get('.user-bubble .user-text').text()).toBe('帮我看一下这个脚本');
    wrapper.unmount();
  });

  it('超限文本附件卡片标出仅预览前 200KB，并仍显示完整体积', () => {
    const wrapper = mount(MessageBubble, {
      props: {
        msg: {
          role: 'user',
          content: '统计一下',
          attachments: [
            {
              path: 'E:/data/scripts.sql',
              name: 'scripts.sql',
              ext: 'sql',
              size: 3932160,
              truncated: true,
            },
          ],
        },
      },
    });

    const card = wrapper.get('[data-test="user-file-card"]');
    expect(card.get('.uf-size').text()).toBe('3.75 MB');
    expect(card.get('[data-test="user-file-truncated"]').text()).toBe('仅预览前 200KB');
    expect(card.attributes('title')).toContain('模型上下文仅含前 200KB');
    wrapper.unmount();
  });
});
