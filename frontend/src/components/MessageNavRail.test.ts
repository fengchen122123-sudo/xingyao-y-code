import { describe, expect, it, vi } from 'vitest';
import { nextTick } from 'vue';
import { mount } from '@vue/test-utils';
import MessageNavRail from './MessageNavRail.vue';

function makeEl(top: number, height: number, text?: string): HTMLElement {
  return {
    getBoundingClientRect: () => ({
      top,
      height,
      left: 0,
      right: 0,
      bottom: top + height,
      width: 0,
    }),
    querySelector: (sel: string) => {
      if (sel === '.user-text' && text !== undefined) {
        return { textContent: text } as HTMLElement;
      }
      return null;
    },
  } as unknown as HTMLElement;
}

function makeScrollEl(overrides: Record<string, number> = {}): HTMLElement {
  return {
    scrollTop: 0,
    scrollHeight: 600,
    clientHeight: 600,
    scrollTo: vi.fn(),
    addEventListener: () => {},
    removeEventListener: () => {},
    getBoundingClientRect: () => ({ top: 0, height: 600 }),
    ...overrides,
  } as unknown as HTMLElement;
}

describe('MessageNavRail', () => {
  it('按用户消息数量渲染对应个数的红点', async () => {
    const els = [makeEl(100, 40), makeEl(300, 40), makeEl(500, 40)];
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => makeScrollEl(),
        getUserMsgElements: () => els,
      },
    });
    await nextTick();

    expect(wrapper.findAll('[data-test="rail-dot"]').length).toBe(3);
  });

  it('悬停红点显示消息内容', async () => {
    const els = [makeEl(100, 40, '帮我查一下库存'), makeEl(300, 40, '好的谢谢')];
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => makeScrollEl(),
        getUserMsgElements: () => els,
      },
      global: { stubs: { teleport: true } },
    });
    await nextTick();

    const dots = wrapper.findAll('[data-test="rail-dot"]');
    await dots[0].trigger('mouseenter');
    expect(wrapper.find('[data-test="rail-tip"]').text()).toBe('帮我查一下库存');
    await dots[1].trigger('mouseenter');
    expect(wrapper.find('[data-test="rail-tip"]').text()).toBe('好的谢谢');
  });

  it('消息过长时截断显示，不加完整内容', async () => {
    const long = 'x'.repeat(150);
    const els = [makeEl(100, 40, long)];
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => makeScrollEl(),
        getUserMsgElements: () => els,
      },
      global: { stubs: { teleport: true } },
    });
    await nextTick();

    await wrapper.find('[data-test="rail-dot"]').trigger('mouseenter');
    const tip = wrapper.find('[data-test="rail-tip"]').text();
    expect(tip).toBe(`${'x'.repeat(100)}…`);
    expect(tip.length).toBeLessThan(long.length);
  });

  it('纯图片消息（无文字）退回索引标签', async () => {
    const els = [makeEl(100, 40, '')];
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => makeScrollEl(),
        getUserMsgElements: () => els,
      },
      global: { stubs: { teleport: true } },
    });
    await nextTick();

    await wrapper.find('[data-test="rail-dot"]').trigger('mouseenter');
    expect(wrapper.find('[data-test="rail-tip"]').text()).toBe('跳转到第 1 条我的消息');
  });

  it('点击红点滚动到对应消息并发出 jumpStart', async () => {
    const els = [makeEl(100, 40), makeEl(500, 40)];
    const scrollEl = makeScrollEl({ scrollHeight: 5000 });

    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => scrollEl,
        getUserMsgElements: () => els,
      },
    });
    await nextTick();

    await wrapper.findAll('[data-test="rail-dot"]')[1].trigger('click');
    expect(scrollEl.scrollTo).toHaveBeenCalledWith({ top: 500 - 16, behavior: 'smooth' });
    expect(wrapper.emitted('jumpStart')).toBeTruthy();
    wrapper.unmount();
  });

  it('没有用户消息时不渲染轨道', () => {
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => makeScrollEl(),
        getUserMsgElements: () => [],
      },
    });
    expect(wrapper.find('[data-test="nav-rail"]').exists()).toBe(false);
  });

  it('点击红点立即高亮为当前消息，其余保持浅灰', async () => {
    const els = [makeEl(100, 40), makeEl(300, 40), makeEl(500, 40)];
    const scrollEl = makeScrollEl();
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => scrollEl,
        getUserMsgElements: () => els,
      },
    });
    await nextTick();

    const dots = wrapper.findAll('[data-test="rail-dot"]');
    await dots[2].trigger('click');
    expect(dots[2].classes()).toContain('active');
    expect(dots[0].classes()).not.toContain('active');
    expect(dots[1].classes()).not.toContain('active');
    wrapper.unmount();
  });

  it('停在底部时高亮最后一条（顶部在中线下方也算当前）', async () => {
    const els = [makeEl(100, 40), makeEl(200, 40), makeEl(400, 40)];
    const scrollEl = makeScrollEl();
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => scrollEl,
        getUserMsgElements: () => els,
      },
    });
    await nextTick();
    await nextTick();

    const dots = wrapper.findAll('[data-test="rail-dot"]');
    expect(dots[2].classes()).toContain('active');
    expect(dots[0].classes()).not.toContain('active');
    expect(dots[1].classes()).not.toContain('active');
  });

  // 导航有 3 条、气泡只数到 2 条时，旧算法用「分界 + 气泡数 - 1」会亮在第 2 颗。
  // 人已经停在对话底部（最后一轮），高亮必须是最后一颗。
  it('贴底且 DOM 气泡少于导航条数时，高亮最后一颗而不是倒数第二颗', async () => {
    const els = [makeEl(100, 40), makeEl(400, 40)];
    const scrollEl = makeScrollEl();
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => scrollEl,
        getUserMsgElements: () => els,
        navItems: [
          { id: 10, preview: '第一条' },
          { id: 20, preview: '第二条' },
          { id: 30, preview: '第三条' },
        ],
        loadedFirstId: 10,
      },
    });
    await nextTick();
    await nextTick();

    const dots = wrapper.findAll('[data-test="rail-dot"]');
    expect(dots).toHaveLength(3);
    expect(dots[2].classes()).toContain('active');
    expect(dots[1].classes()).not.toContain('active');
    wrapper.unmount();
  });

  it('中线落在后面的气泡上时按 data-msg-id 对齐，不因前面缺气泡错位', async () => {
    const scrollEl = makeScrollEl({ scrollHeight: 2000, clientHeight: 600, scrollTop: 500 });
    const second = makeEl(100, 40);
    const third = makeEl(200, 40);
    (second as HTMLElement & { dataset: { msgId: string } }).dataset = { msgId: '20' };
    (third as HTMLElement & { dataset: { msgId: string } }).dataset = { msgId: '30' };
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => scrollEl,
        getUserMsgElements: () => [second, third],
        navItems: [
          { id: 10, preview: '第一条' },
          { id: 20, preview: '第二条' },
          { id: 30, preview: '第三条' },
        ],
        loadedFirstId: 10,
      },
    });
    await nextTick();
    await nextTick();

    const dots = wrapper.findAll('[data-test="rail-dot"]');
    expect(dots[2].classes()).toContain('active');
    expect(dots[1].classes()).not.toContain('active');
    wrapper.unmount();
  });

  it('贴底时点前面的红点，随后的 refresh 不会把高亮拽回最后一条', async () => {
    const els = [makeEl(100, 40), makeEl(220, 40), makeEl(400, 40)];
    const scrollEl = makeScrollEl();
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => scrollEl,
        getUserMsgElements: () => els,
        navItems: [
          { id: 10, preview: '第一条' },
          { id: 20, preview: '第二条' },
          { id: 30, preview: '第三条' },
        ],
        loadedFirstId: 10,
      },
    });
    await nextTick();
    await nextTick();

    const dots = wrapper.findAll('[data-test="rail-dot"]');
    await dots[0].trigger('click');
    expect(dots[0].classes()).toContain('active');
    (wrapper.vm as unknown as { refresh: () => void }).refresh();
    await nextTick();
    const after = wrapper.findAll('[data-test="rail-dot"]');
    expect(after[0].classes()).toContain('active');
    expect(after[2].classes()).not.toContain('active');
    wrapper.unmount();
  });

  it('浏览历史中按视口中线高亮当前消息', async () => {
    const els = [makeEl(100, 40), makeEl(200, 40), makeEl(400, 40)];
    const scrollEl = makeScrollEl({ scrollHeight: 2000, clientHeight: 600, scrollTop: 500 });
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => scrollEl,
        getUserMsgElements: () => els,
      },
    });
    await nextTick();
    await nextTick();

    const dots = wrapper.findAll('[data-test="rail-dot"]');
    expect(dots[1].classes()).toContain('active');
    expect(dots[2].classes()).not.toContain('active');
  });

  function makeJumpHarness() {
    const scrollEl = document.createElement('div');
    Object.defineProperty(scrollEl, 'clientHeight', { value: 600, configurable: true });
    Object.defineProperty(scrollEl, 'scrollHeight', { value: 5000, configurable: true });
    scrollEl.scrollTop = 0;
    scrollEl.getBoundingClientRect = () => ({ top: 0, height: 600 } as DOMRect);
    const scrollCalls: Array<{ top: number; behavior: string }> = [];
    scrollEl.scrollTo = ((opts: any) => {
      scrollCalls.push({ top: opts?.top, behavior: opts?.behavior });
      scrollEl.scrollTop = opts?.top ?? 0;
    }) as unknown as typeof scrollEl.scrollTo;
    document.body.appendChild(scrollEl);

    const msgEl = document.createElement('div');
    msgEl.className = 'msg-user';
    msgEl.innerHTML = '<span class="user-text">目标</span>';
    let msgTop = 3000;
    msgEl.getBoundingClientRect = () => ({ top: msgTop - scrollEl.scrollTop, height: 40 } as DOMRect);
    document.body.appendChild(msgEl);

    return {
      scrollEl,
      msgEl,
      scrollCalls,
      setMsgTop: (v: number) => { msgTop = v; },
    };
  }

  function cleanup(harness: { scrollEl: HTMLElement; msgEl: HTMLElement }) {
    harness.scrollEl.remove();
    harness.msgEl.remove();
  }

  it('定位后目标漂移：检查点有限校正重新钉回', async () => {
    vi.useFakeTimers();
    const h = makeJumpHarness();
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => h.scrollEl,
        getUserMsgElements: () => [h.msgEl],
      },
    });
    await nextTick();
    await wrapper.find('[data-test="rail-dot"]').trigger('click');
    expect(h.scrollCalls.length).toBe(1);
    expect(h.scrollCalls[0]).toEqual({ top: 3000 - 16, behavior: 'smooth' });

    h.setMsgTop(3600);
    vi.advanceTimersByTime(800);
    await nextTick();
    expect(h.scrollCalls.length).toBe(2);
    expect(h.scrollCalls[1]).toEqual({ top: 3600 - 16, behavior: 'auto' });

    // 再推进到兜底：已对齐，不再产生任何校正
    vi.advanceTimersByTime(2000);
    await nextTick();
    expect(h.scrollCalls.length).toBe(2);

    wrapper.unmount();
    cleanup(h);
    vi.useRealTimers();
  });

  it('检查点到达时滚动仍在进行：本次不校正（不打断平滑动画）', async () => {
    vi.useFakeTimers();
    const h = makeJumpHarness();
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => h.scrollEl,
        getUserMsgElements: () => [h.msgEl],
      },
    });
    await nextTick();
    await wrapper.find('[data-test="rail-dot"]').trigger('click');
    expect(h.scrollCalls.length).toBe(1);

    h.setMsgTop(3600);
    vi.advanceTimersByTime(700);
    h.scrollEl.dispatchEvent(new Event('scroll'));
    vi.advanceTimersByTime(100);
    await nextTick();
    expect(h.scrollCalls.length).toBe(1);

    wrapper.unmount();
    cleanup(h);
    vi.useRealTimers();
  });

  it('目标持续漂移时校正次数有上限（绝不无限校正）', async () => {
    vi.useFakeTimers();
    const h = makeJumpHarness();
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => h.scrollEl,
        getUserMsgElements: () => [h.msgEl],
      },
    });
    await nextTick();
    await wrapper.find('[data-test="rail-dot"]').trigger('click');
    expect(h.scrollCalls.length).toBe(1);

    h.setMsgTop(3600);
    vi.advanceTimersByTime(800);
    await nextTick();
    h.setMsgTop(4200);
    vi.advanceTimersByTime(700);
    await nextTick();
    h.setMsgTop(4800);
    vi.advanceTimersByTime(3000); // 兜底及以后：不再校正
    await nextTick();

    expect(h.scrollCalls.filter(c => c.behavior === 'auto').length).toBe(2);
    expect(h.scrollCalls.length).toBe(3);

    wrapper.unmount();
    cleanup(h);
    vi.useRealTimers();
  });

  it('内容不可滚时目标 clamp 到边界：不产生无效校正（防死循环回归）', async () => {
    vi.useFakeTimers();
    const scrollEl = document.createElement('div');
    Object.defineProperty(scrollEl, 'clientHeight', { value: 600, configurable: true });
    Object.defineProperty(scrollEl, 'scrollHeight', { value: 600, configurable: true }); // 不可滚
    scrollEl.scrollTop = 0;
    scrollEl.getBoundingClientRect = () => ({ top: 0, height: 600 } as DOMRect);
    const scrollCalls: Array<{ top: number; behavior: string }> = [];
    scrollEl.scrollTo = ((opts: any) => {
      scrollCalls.push({ top: opts?.top, behavior: opts?.behavior });
      scrollEl.scrollTop = opts?.top ?? 0;
    }) as unknown as typeof scrollEl.scrollTo;
    document.body.appendChild(scrollEl);

    const msgEl = document.createElement('div');
    msgEl.className = 'msg-user';
    msgEl.innerHTML = '<span class="user-text">目标</span>';
    msgEl.getBoundingClientRect = () => ({ top: 20 - scrollEl.scrollTop, height: 40 } as DOMRect);
    document.body.appendChild(msgEl);

    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => scrollEl,
        getUserMsgElements: () => [msgEl],
      },
    });
    await nextTick();
    await wrapper.find('[data-test="rail-dot"]').trigger('click');
    expect(scrollCalls.length).toBe(1);
    expect(scrollCalls[0].top).toBe(0);

    vi.advanceTimersByTime(3000);
    await nextTick();
    expect(scrollCalls.length).toBe(1);

    wrapper.unmount();
    scrollEl.remove();
    msgEl.remove();
    vi.useRealTimers();
  });

  it('用户滚轮接管：取消后续校正', async () => {
    vi.useFakeTimers();
    const h = makeJumpHarness();
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => h.scrollEl,
        getUserMsgElements: () => [h.msgEl],
      },
    });
    await nextTick();
    await wrapper.find('[data-test="rail-dot"]').trigger('click');
    expect(h.scrollCalls.length).toBe(1);

    h.setMsgTop(3600);
    h.scrollEl.dispatchEvent(new Event('wheel'));
    vi.advanceTimersByTime(3000);
    await nextTick();
    expect(h.scrollCalls.length).toBe(1);

    wrapper.unmount();
    cleanup(h);
    vi.useRealTimers();
  });

  it('检查点全部因滚动跳过时：兜底做最后一次校正后收尾', async () => {
    vi.useFakeTimers();
    const h = makeJumpHarness();
    const wrapper = mount(MessageNavRail, {
      props: {
        getScrollEl: () => h.scrollEl,
        getUserMsgElements: () => [h.msgEl],
      },
    });
    await nextTick();
    await wrapper.find('[data-test="rail-dot"]').trigger('click');
    expect(h.scrollCalls.length).toBe(1);

    h.setMsgTop(3600);
    vi.advanceTimersByTime(700);
    h.scrollEl.dispatchEvent(new Event('scroll'));
    vi.advanceTimersByTime(100);
    await nextTick();
    expect(h.scrollCalls.length).toBe(1);
    vi.advanceTimersByTime(600);
    h.scrollEl.dispatchEvent(new Event('scroll'));
    vi.advanceTimersByTime(100);
    await nextTick();
    expect(h.scrollCalls.length).toBe(1);
    // 2500ms 兜底：最终校正一次并收尾（动画期撑高的目标被重钉回）
    vi.advanceTimersByTime(1000);
    await nextTick();
    expect(h.scrollCalls.length).toBe(2);
    expect(h.scrollCalls[1]).toEqual({ top: 3600 - 16, behavior: 'auto' });
    vi.advanceTimersByTime(2000);
    await nextTick();
    expect(h.scrollCalls.length).toBe(2);

    wrapper.unmount();
    cleanup(h);
    vi.useRealTimers();
  });
});
