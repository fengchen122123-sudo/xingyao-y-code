import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import TurnGroup from './TurnGroup.vue';
import type { TurnGroupInfo } from '../utils/turnGroups';
import { useAppStore, type ChatMessage } from '../stores/appStore';

beforeEach(() => setActivePinia(createPinia()));

function user(text: string): ChatMessage {
  return { role: 'user', content: text };
}

function assistant(opts: Partial<ChatMessage> = {}): ChatMessage {
  return {
    role: 'assistant',
    content: '',
    reasoning_content: '',
    tool_calls: [],
    legacy_diffs: [],
    execution_state: 'completed',
    ...opts,
  };
}

function finishedGroup(): TurnGroupInfo {
  return {
    userMsg: user('帮我修个 bug'),
    middle: [
      assistant({ content: '先看代码', tool_calls: [{ id: 't1' } as any] }),
      assistant({ content: '再跑测试', tool_calls: [{ id: 't2' } as any] }),
    ],
    tail: [assistant({ content: '修复完成' })],
    running: false,
    state: 'completed',
    turnId: '',
  };
}

describe('TurnGroup', () => {
  it('T09 界面行为中立回归：先错后修 / 未解决错误 / 未测三种场景不新增状态徽章或验收卡片', () => {
    const scenarios: Array<{ label: string; group: TurnGroupInfo; expectedTail: string }> = [
      {
        label: 'fail-then-fix',
        expectedTail: '问题已修复并通过复测。',
        group: {
          userMsg: user('修复单测'),
          middle: [
            assistant({ content: '运行 pytest 失败：AssertionError', tool_calls: [{ id: 'tc1', name: 'execute_command' } as any] }),
            assistant({ content: '修改 core/foo.py 并重新运行', tool_calls: [{ id: 'tc2', name: 'edit_file' } as any, { id: 'tc3', name: 'execute_command' } as any] }),
          ],
          tail: [assistant({ content: '问题已修复并通过复测。' })],
          running: false,
          state: 'completed',
          turnId: 'turn-fix',
        },
      },
      {
        label: 'unresolved-error',
        expectedTail: '仍有 1 个环境依赖错误未能消除，已在正文说明。',
        group: {
          userMsg: user('修好构建'),
          middle: [
            assistant({ content: '构建失败：缺少外部驱动', tool_calls: [{ id: 'tc4', name: 'execute_command' } as any] }),
          ],
          tail: [assistant({ content: '仍有 1 个环境依赖错误未能消除，已在正文说明。' })],
          running: false,
          state: 'completed',
          turnId: 'turn-err',
        },
      },
      {
        label: 'untested',
        expectedTail: '已按要求完成静态说明调整。',
        group: {
          userMsg: user('调整注释'),
          middle: [
            assistant({ content: '更新注释内容', tool_calls: [{ id: 'tc5', name: 'edit_file' } as any] }),
          ],
          tail: [assistant({ content: '已按要求完成静态说明调整。' })],
          running: false,
          state: 'completed',
          turnId: 'turn-untested',
        },
      },
    ];

    for (const sc of scenarios) {
      const wrapper = mount(TurnGroup, { props: { group: sc.group } });
      const head = wrapper.get('.fold-head');
      expect(head.text()).toBe('执行过程');
      expect(head.text()).not.toMatch(/通过率|验收通过|部分完成|关键受阻|红灯|pass rate/i);
      expect(wrapper.find('[data-test="acceptance-card"]').exists()).toBe(false);
      expect(wrapper.find('[data-test="test-pass-rate"]').exists()).toBe(false);
      expect(wrapper.text()).toContain(sc.expectedTail);
    }
  });

  it('回合结束后中间过程默认折叠，只显示摘要头与最终总结', () => {
    const wrapper = mount(TurnGroup, { props: { group: finishedGroup() } });

    const head = wrapper.get('.fold-head');
    expect(head.attributes('aria-expanded')).toBe('false');
    expect(head.text()).toBe('执行过程');
    expect(wrapper.find('.fold-body').exists()).toBe(true);
    expect((wrapper.find('.fold-body').element as HTMLElement).style.display).toBe('none');
    expect(wrapper.text()).toContain('修复完成');
    expect(wrapper.find('.fold-body').text()).toContain('先看代码');
  });

  it('执行时展开，成功后仅显示总用时，失败时保留详情', async () => {
    const group = finishedGroup();
    group.userMsg!.turnElapsedS = 97;
    const wrapper = mount(TurnGroup, { props: { group: { ...group, running: true } } });
    expect(wrapper.get('.xy-process-head').attributes('aria-expanded')).toBe('true');
    await wrapper.setProps({ group });
    expect(wrapper.get('.fold-head').text()).toBe('用时 1分钟 37秒');
    expect(wrapper.get('.fold-head').attributes('aria-expanded')).toBe('false');
    await wrapper.setProps({ group: { ...group, state: 'error' } });
    expect(wrapper.get('.fold-head').attributes('aria-expanded')).toBe('true');
    expect(wrapper.get('.fold-head').text()).toContain('执行失败');
  });

  it('点击摘要头展开中间过程，再点收起', async () => {
    const wrapper = mount(TurnGroup, { props: { group: finishedGroup() } });

    await wrapper.get('.fold-head').trigger('click');
    expect(wrapper.get('.fold-head').attributes('aria-expanded')).toBe('true');
    expect((wrapper.find('.fold-body').element as HTMLElement).style.display).not.toBe('none');

    await wrapper.get('.fold-head').trigger('click');
    expect(wrapper.get('.fold-head').attributes('aria-expanded')).toBe('false');
  });

  it('回合运行中：无折叠头，中间过程逐条实时显示', () => {
    const group: TurnGroupInfo = {
      userMsg: user('跑个任务'),
      middle: [assistant({ content: '中间轮', execution_state: 'completed' })],
      tail: [assistant({ content: '', execution_state: 'running' })],
      running: true,
      state: 'completed',
      turnId: '',
    };
    const wrapper = mount(TurnGroup, { props: { group } });

    expect(wrapper.find('.fold-head').exists()).toBe(false);
    expect(wrapper.text()).toContain('中间轮');
  });

  it('单轮简单问答（无中间过程）：不显示折叠头', () => {
    const group: TurnGroupInfo = {
      userMsg: user('你好'),
      middle: [],
      tail: [assistant({ content: '你好！' })],
      running: false,
      state: 'completed',
      turnId: '',
    };
    const wrapper = mount(TurnGroup, { props: { group } });

    expect(wrapper.find('.fold-head').exists()).toBe(false);
    expect(wrapper.text()).toContain('你好！');
  });

  it('取消的回合摘要头显示已取消', () => {
    const group = finishedGroup();
    group.state = 'cancelled';
    const wrapper = mount(TurnGroup, { props: { group } });

    expect(wrapper.get('.fold-head').text()).toContain('已取消');
  });

  it('总结轮之后的 error 消息挂在折叠区外始终可见', () => {
    const group = finishedGroup();
    group.tail.push({ role: 'error', content: '导出失败' });
    const wrapper = mount(TurnGroup, { props: { group } });

    expect(wrapper.text()).toContain('导出失败');
    expect(wrapper.find('.fold-body').text()).not.toContain('导出失败');
  });

  it('折叠收起时名字行只落在组尾总结上', () => {
    const wrapper = mount(TurnGroup, { props: { group: finishedGroup() } });

    expect(wrapper.findAll('.assistant-name')).toHaveLength(1);
    expect(wrapper.find('.fold-body .assistant-name').exists()).toBe(false);
  });

  it('展开折叠区后身份行仍固定在顶部且只有一处', async () => {
    const wrapper = mount(TurnGroup, { props: { group: finishedGroup() } });

    await wrapper.get('.fold-head').trigger('click');

    expect(wrapper.findAll('.assistant-name')).toHaveLength(1);
    expect(wrapper.find('.fold-body .assistant-name').exists()).toBe(false);
  });

  it('回合运行中名字行只出现在中间过程首条', () => {
    const group: TurnGroupInfo = {
      userMsg: user('跑个任务'),
      middle: [
        assistant({ content: '中间轮' }),
        assistant({ content: '第二中间轮' }),
      ],
      tail: [assistant({ content: '', execution_state: 'running' })],
      running: true,
      state: 'completed',
      turnId: '',
    };
    const wrapper = mount(TurnGroup, { props: { group } });

    expect(wrapper.findAll('.assistant-name')).toHaveLength(1);
  });

  it('中间过程助手消息不重复渲染性能指标栏，仅末尾结果保留', () => {
    const metrics = { duration_s: 2.34, token_speed: 58.2, completion_tokens: 142 };
    const group: TurnGroupInfo = {
      userMsg: user('跑个任务'),
      middle: [
        assistant({ content: '中间轮 1', metrics: { duration_s: 1.2, token_speed: 40.0, completion_tokens: 50 } }),
        assistant({ content: '中间轮 2', metrics: { duration_s: 1.8, token_speed: 45.0, completion_tokens: 80 } }),
      ],
      tail: [assistant({ content: '最终回复', metrics })],
      running: true,
      state: 'completed',
      turnId: '',
    };
    const wrapper = mount(TurnGroup, { props: { group } });

    const bars = wrapper.findAll('.msg-metrics-bar');
    expect(bars).toHaveLength(1);
    expect(bars[0].text()).toContain('58.2 t/s');
    wrapper.unmount();
  });

  it('回合执行中仅在过程头显示当前 token 速度', async () => {
    const store = useAppStore();
    store.streamingSpeed = 184.1;
    const group: TurnGroupInfo = {
      userMsg: user('跑个任务'),
      middle: [assistant({ content: '先查一下', tool_calls: [{ id: 't1' } as any], execution_state: 'running' })],
      tail: [assistant({ content: '正在写', execution_state: 'running' })],
      running: true,
      state: 'completed',
      turnId: '',
    };
    const wrapper = mount(TurnGroup, {
      props: { group, runningElapsedText: '19s' },
    });

    expect(wrapper.get('[data-test="running-process-meta"]').text()).toContain('184.1 t/s');
    expect(wrapper.get('[data-test="running-process-meta"]').text()).toContain('19s');
    expect(wrapper.find('[data-test="live-token-speed"]').exists()).toBe(false);

    await wrapper.get('.xy-process-head').trigger('click');
    expect(wrapper.get('.xy-shimmer-text').text()).toContain('184.1 t/s');

    store.streamingSpeed = 0;
    await wrapper.vm.$nextTick();
    expect(wrapper.find('[data-test="live-token-speed"]').exists()).toBe(false);
    expect(wrapper.get('.xy-shimmer-text').text()).not.toContain('t/s');
    wrapper.unmount();
  });

  it('没有执行过程时，生成中的速度仍显示在回合底部', async () => {
    const store = useAppStore();
    store.streamingSpeed = 50;
    const group: TurnGroupInfo = {
      userMsg: user('你好'),
      middle: [],
      tail: [assistant({ content: '正在回答', execution_state: 'running' })],
      running: true,
      state: 'completed',
      turnId: '',
    };
    const wrapper = mount(TurnGroup, { props: { group } });

    expect(wrapper.find('[data-test="running-process-meta"]').exists()).toBe(false);
    expect(wrapper.get('[data-test="live-token-speed"]').text()).toBe('50 t/s');
    wrapper.unmount();
  });

  it('回合结束后只展示总用时，模型耗时留在展开的详情中', () => {
    const metrics = { duration_s: 19, token_speed: 184.1, completion_tokens: 2694 };
    const group: TurnGroupInfo = {
      userMsg: user('跑个任务'),
      middle: [assistant({ content: '先编译', tool_calls: [{ id: 't1' } as any] })],
      tail: [assistant({ content: '完成', metrics })],
      running: false,
      state: 'completed',
      turnId: '',
    };
    group.userMsg!.turnElapsedS = 25;
    const wrapper = mount(TurnGroup, { props: { group } });

    expect(wrapper.get('[data-test="turn-total-duration"]').text()).toBe('用时 25秒');
    const bar = wrapper.get('[data-test="msg-metrics"]');
    expect(bar.text()).toContain('184.1 t/s');
    expect(bar.text()).toContain('25秒');
    expect(bar.text()).not.toContain('19s');
    expect(bar.attributes('title')).toContain('任务总时长: 25秒');
    expect(bar.attributes('title')).toContain('模型耗时: 19s');
    wrapper.unmount();
  });

  it('回合完成后在底部显示重新生成和复制按钮，运行中不显示', () => {
    const doneGroup = finishedGroup();
    doneGroup.userMsg!._msg_id = 88;
    const doneWrapper = mount(TurnGroup, { props: { group: doneGroup } });

    expect(doneWrapper.find('.xy-turn-footer [data-test="turn-regenerate-btn"]').exists()).toBe(true);
    expect(doneWrapper.find('.xy-turn-footer [data-test="turn-copy-btn"]').exists()).toBe(true);
    doneWrapper.unmount();

    const runningGroup: TurnGroupInfo = {
      userMsg: { role: 'user', content: '跑个任务', _msg_id: 89 },
      middle: [assistant({ content: '中间过程', execution_state: 'completed' })],
      tail: [assistant({ content: '正在输出', execution_state: 'running' })],
      running: true,
      state: 'completed',
      turnId: '',
    };
    const runningWrapper = mount(TurnGroup, { props: { group: runningGroup } });
    expect(runningWrapper.find('[data-test="turn-regenerate-btn"]').exists()).toBe(false);
    expect(runningWrapper.find('[data-test="turn-copy-btn"]').exists()).toBe(false);
    runningWrapper.unmount();
  });

  it('点击复制按钮只复制助手输出的正文，不含思考过程、工具过程或错误提示', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });

    const group: TurnGroupInfo = {
      userMsg: { role: 'user', content: '查一下配置', _msg_id: 90 },
      middle: [
        assistant({
          content: '先读取文件检查',
          reasoning_content: '中间思考过程',
          tool_calls: [{ id: 't1' } as any],
        }),
      ],
      tail: [
        assistant({
          content: '  最终输出的正文内容  ',
          reasoning_content: '尾轮思考过程',
          tool_calls: [{ id: 't2' } as any],
        }),
        { role: 'error', content: '附加错误提示' },
      ],
      running: false,
      state: 'completed',
      turnId: '',
    };
    const wrapper = mount(TurnGroup, { props: { group } });

    await wrapper.get('[data-test="turn-copy-btn"]').trigger('click');
    await flushPromises();

    expect(writeText).toHaveBeenCalledTimes(1);
    expect(writeText).toHaveBeenCalledWith('最终输出的正文内容');
    wrapper.unmount();
  });

  it('点击重新生成按钮会调用 editUserMessage 重发本轮问题与图片', async () => {
    const store = useAppStore();
    const saveSpy = vi.spyOn(store, 'saveClipboardImage').mockResolvedValue('C:/tmp/regen-1.png');
    const editSpy = vi.spyOn(store, 'editUserMessage').mockResolvedValue(true);

    const userMsg: ChatMessage = {
      role: 'user',
      content: '  帮我看下这张图  ',
      _msg_id: 91,
      images: ['data:image/png;base64,AAA', 'C:/tmp/existing.png'],
    };
    const group: TurnGroupInfo = {
      userMsg,
      middle: [],
      tail: [assistant({ content: '已查看图片' })],
      running: false,
      state: 'completed',
      turnId: '',
    };
    const wrapper = mount(TurnGroup, { props: { group } });

    await wrapper.get('[data-test="turn-regenerate-btn"]').trigger('click');
    await flushPromises();

    expect(saveSpy).toHaveBeenCalledWith('data:image/png;base64,AAA');
    expect(editSpy).toHaveBeenCalledWith(
      userMsg,
      '帮我看下这张图',
      ['C:/tmp/regen-1.png', 'C:/tmp/existing.png'],
    );
    wrapper.unmount();
  });

  it('无输出正文时不显示复制按钮，无 _msg_id 时不显示重新生成按钮', () => {
    const emptyOutputGroup: TurnGroupInfo = {
      userMsg: { role: 'user', content: '提问', _msg_id: 92 },
      middle: [assistant({ content: '中间工具调用', tool_calls: [{ id: 't1' } as any] })],
      tail: [assistant({ content: '   ', reasoning_content: '只有思考' })],
      running: false,
      state: 'completed',
      turnId: '',
    };
    const w1 = mount(TurnGroup, { props: { group: emptyOutputGroup } });
    expect(w1.find('[data-test="turn-regenerate-btn"]').exists()).toBe(true);
    expect(w1.find('[data-test="turn-copy-btn"]').exists()).toBe(false);
    w1.unmount();

    const unpersistedUserGroup: TurnGroupInfo = {
      userMsg: { role: 'user', content: '未入库提问' },
      middle: [],
      tail: [assistant({ content: '有输出正文' })],
      running: false,
      state: 'completed',
      turnId: '',
    };
    const w2 = mount(TurnGroup, { props: { group: unpersistedUserGroup } });
    expect(w2.find('[data-test="turn-regenerate-btn"]').exists()).toBe(false);
    expect(w2.find('[data-test="turn-copy-btn"]').exists()).toBe(true);
    w2.unmount();
  });

  it('已固定模型名称的回合在底部切换模型后保持原模型显示不变', async () => {
    const store = useAppStore();
    store.activeModelName = 'deepseek-v4.1-flash-1017';
    const group: TurnGroupInfo = {
      userMsg: { role: 'user', content: '上一轮问题', _msg_id: 93 },
      middle: [],
      tail: [assistant({ content: '上一轮回答', model_name: 'deepseek-v4.1-flash-1017' })],
      running: false,
      state: 'completed',
      turnId: '',
    };
    const wrapper = mount(TurnGroup, { props: { group } });

    expect(wrapper.get('.an-agent').attributes('title')).toBe('deepseek-v4.1-flash-1017');
    store.activeModelName = 'glm-5.3-flash';
    await wrapper.vm.$nextTick();

    expect(wrapper.get('.an-agent').attributes('title')).toBe('deepseek-v4.1-flash-1017');
    wrapper.unmount();
  });

  it('缺少 model_name 的旧消息不跟随底部 activeModelName 变化', async () => {
    const store = useAppStore();
    store.activeModelName = 'deepseek-v4.1-flash-1017';
    const group: TurnGroupInfo = {
      userMsg: { role: 'user', content: '旧问题' },
      middle: [],
      tail: [assistant({ content: '旧回答' })],
      running: false,
      state: 'completed',
      turnId: '',
    };
    const wrapper = mount(TurnGroup, { props: { group } });

    expect(wrapper.get('.an-agent').attributes('title')).toBe('');
    store.activeModelName = 'glm-5.3-flash';
    await wrapper.vm.$nextTick();

    expect(wrapper.get('.an-agent').attributes('title')).toBe('');
    wrapper.unmount();
  });

  it('仅有 user 与 error/notice（无 assistant）时直接渲染提示或报错卡片，不整段隐藏', () => {
    const groupErr: TurnGroupInfo = {
      userMsg: user('/笔记本目录'),
      middle: [],
      tail: [{ role: 'error', content: '对端星瑶暂不支持此接口（HTTP 404）' }],
      running: false,
      state: 'completed',
      turnId: '',
    };
    const w1 = mount(TurnGroup, { props: { group: groupErr } });
    expect(w1.text()).toContain('对端星瑶暂不支持此接口（HTTP 404）');
    expect(w1.find('.assistant-name').exists()).toBe(false);
    expect(w1.find('.fold-head').exists()).toBe(false);
    w1.unmount();

    const groupNotice: TurnGroupInfo = {
      userMsg: user('/笔记本目录'),
      middle: [],
      tail: [{ role: 'notice', content: '节点【笔记本】工作目录（共 2 个）' }],
      running: false,
      state: 'completed',
      turnId: '',
    };
    const w2 = mount(TurnGroup, { props: { group: groupNotice } });
    expect(w2.text()).toContain('节点【笔记本】工作目录（共 2 个）');
    expect(w2.find('.assistant-name').exists()).toBe(false);
    w2.unmount();
  });

  it('最新已完成回合渲染 3 条横向胶囊追问建议，点击直接发送并收起', async () => {
    const store = useAppStore();
    const sendSpy = vi.spyOn(store, 'sendMessage').mockResolvedValue();
    store.followupSuggestions = [
      { label: '继续操作电脑修改', prompt: '继续操作电脑，按这 4 步打开 Step Studio 修改并验证' },
      { label: '先看三处代码改动', prompt: '先把三处改动的代码方案列给我确认' },
      { label: '改用本地导出包修改', prompt: '我手上有本地导出包，怎么发路径给你' },
    ];
    const group: TurnGroupInfo = {
      userMsg: user('看下项目'),
      middle: [],
      tail: [assistant({ content: '请回一句「继续操作电脑」。' })],
      running: false,
      state: 'completed',
      turnId: 't-1',
    };
    const wrapper = mount(TurnGroup, { props: { group, isLast: true } });

    const chips = wrapper.findAll('[data-test="turn-followup-chip"]');
    expect(chips).toHaveLength(3);
    expect(chips[0].text()).toContain('继续操作电脑修改');
    expect(chips[0].attributes('title')).toBe('继续操作电脑，按这 4 步打开 Step Studio 修改并验证');

    await chips[0].trigger('click');
    await flushPromises();

    expect(sendSpy).toHaveBeenCalledTimes(1);
    expect(sendSpy).toHaveBeenCalledWith('继续操作电脑，按这 4 步打开 Step Studio 修改并验证');
    expect(store.followupSuggestions).toEqual([]);
    expect(wrapper.find('[data-test="turn-followup-chips"]').exists()).toBe(false);
    wrapper.unmount();
  });

  it('非最后一轮、运行中或取消/异常回合不渲染追问建议胶囊', () => {
    const store = useAppStore();
    store.followupSuggestions = [
      { label: '继续修改', prompt: '继续按上面方案修改' },
    ];

    const completed: TurnGroupInfo = {
      userMsg: user('问'),
      middle: [],
      tail: [assistant({ content: '答' })],
      running: false,
      state: 'completed',
      turnId: '',
    };
    const wNotLast = mount(TurnGroup, { props: { group: completed, isLast: false } });
    expect(wNotLast.find('[data-test="turn-followup-chips"]').exists()).toBe(false);
    wNotLast.unmount();

    const wRunning = mount(TurnGroup, { props: { group: { ...completed, running: true }, isLast: true } });
    expect(wRunning.find('[data-test="turn-followup-chips"]').exists()).toBe(false);
    wRunning.unmount();

    const wCancelled = mount(TurnGroup, {
      props: { group: { ...completed, tail: [assistant({ content: '答', cancelled: true })] }, isLast: true },
    });
    expect(wCancelled.find('[data-test="turn-followup-chips"]').exists()).toBe(false);
    wCancelled.unmount();

    const wError = mount(TurnGroup, { props: { group: { ...completed, state: 'error' }, isLast: true } });
    expect(wError.find('[data-test="turn-followup-chips"]').exists()).toBe(false);
    wError.unmount();
  });

  it('已回答的 ask_user 在过程折叠时仍显示单行记录（问题 + 用户回答 + 已回答）', () => {
    const question = '这次本地修复采用哪种数据库权限策略？';
    const answeredCall = {
      id: 'ask-1',
      name: 'ask_user',
      label: '等待用户回答',
      display: {
        category: 'other', action: '等待用户回答', target: question,
        command: '', metrics: {}, error_summary: '', is_skill: false,
      },
      arguments: {
        question,
        options: ['推荐：本地修复接口；数据库仍按指定表/视图授权', '本地改成 Agent 管理员绕过范围限制'],
      },
      result: {
        ok: true,
        summary: '已获得用户回答',
        result: JSON.stringify({
          question,
          selected_index: 0,
          selected: '推荐：本地修复接口；数据库仍按指定表/视图授权',
        }),
      },
    };
    const group: TurnGroupInfo = {
      userMsg: user('帮我修复本地问题'),
      middle: [assistant({ tool_calls: [answeredCall as any] })],
      tail: [assistant({ content: '已按选定方案修复。' })],
      running: false,
      state: 'completed',
      turnId: 'turn-ask',
    };

    const wrapper = mount(TurnGroup, { props: { group } });

    // 中间过程默认折叠，但已回答记录保持在对话流中可见
    expect((wrapper.find('.fold-body').element as HTMLElement).style.display).toBe('none');
    const row = wrapper.get('[data-test="ask-user-answer"]');
    expect(row.text()).toContain(question);
    expect(row.text()).toContain('推荐：本地修复接口；数据库仍按指定表/视图授权');
    expect(row.text()).toContain('已回答');
    expect(wrapper.text()).toContain('已按选定方案修复。');
    wrapper.unmount();

    // 等待回答中（无结果）不渲染记录行，仍由 PermCard 承担
    const pendingCall = { ...answeredCall, id: 'ask-pending', result: undefined };
    const pendingGroup: TurnGroupInfo = {
      userMsg: user('帮我修复本地问题'),
      middle: [assistant({ tool_calls: [pendingCall as any] })],
      tail: [assistant({ content: '等待你的选择。' })],
      running: false,
      state: 'completed',
      turnId: 'turn-ask-pending',
    };
    const pendingWrapper = mount(TurnGroup, { props: { group: pendingGroup } });
    expect(pendingWrapper.find('[data-test="ask-user-answer"]').exists()).toBe(false);
    pendingWrapper.unmount();
  });
});
