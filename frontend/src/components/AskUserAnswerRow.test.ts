import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import AskUserAnswerRow from './AskUserAnswerRow.vue';
import type { AskUserAnswerRecord } from '../utils/askUserRecord';

function makeRecord(overrides: Partial<AskUserAnswerRecord> = {}): AskUserAnswerRecord {
  return {
    callId: 'call-1',
    question: '这次本地修复采用哪种数据库权限策略？',
    options: ['推荐：本地修复接口', '本地改成 Agent 管理员绕过范围限制', '只修掉校验口'],
    selectedIndex: 1,
    selected: '本地改成 Agent 管理员绕过范围限制',
    letter: 'B',
    custom: false,
    cancelled: false,
    decidedBy: '',
    ...overrides,
  };
}

function mountRow(record: AskUserAnswerRecord) {
  return mount(AskUserAnswerRow, {
    props: { record },
    global: { stubs: { AppIcon: true } },
  });
}

describe('AskUserAnswerRow（方案 B：极简单行 + 展开）', () => {
  it('默认只显示单行：问题 + 回答胶囊 + 已回答状态', () => {
    const wrapper = mountRow(makeRecord());

    expect(wrapper.find('[data-test="ask-user-answer-detail"]').exists()).toBe(false);
    expect(wrapper.get('[data-test="ask-user-answer-question"]').text()).toBe('这次本地修复采用哪种数据库权限策略？');
    const value = wrapper.get('[data-test="ask-user-answer-value"]');
    expect(value.text()).toContain('B');
    expect(value.text()).toContain('本地改成 Agent 管理员绕过范围限制');
    expect(wrapper.get('[data-test="ask-user-answer-status"]').text()).toContain('已回答');
  });

  it('点击展开完整卡片：问题、你的回答、全部选项（选中项高亮），再点收起', async () => {
    const wrapper = mountRow(makeRecord());

    await wrapper.get('[data-test="ask-user-answer-line"]').trigger('click');
    expect(wrapper.get('[data-test="ask-user-answer-line"]').attributes('aria-expanded')).toBe('true');
    const detail = wrapper.get('[data-test="ask-user-answer-detail"]');
    expect(detail.text()).toContain('问题');
    expect(detail.text()).toContain('你的回答');
    expect(wrapper.get('[data-test="ask-user-answer-full-question"]').text()).toBe('这次本地修复采用哪种数据库权限策略？');

    const options = wrapper.findAll('[data-test^="ask-user-answer-option-"]');
    expect(options).toHaveLength(3);
    expect(options[0].classes()).not.toContain('is-picked');
    expect(options[1].classes()).toContain('is-picked');
    expect(options[1].text()).toContain('B');

    await wrapper.get('[data-test="ask-user-answer-line"]').trigger('click');
    expect(wrapper.find('[data-test="ask-user-answer-detail"]').exists()).toBe(false);
  });

  it('键盘 Enter 可展开/收起', async () => {
    const wrapper = mountRow(makeRecord());

    await wrapper.get('[data-test="ask-user-answer-line"]').trigger('keydown.enter');
    expect(wrapper.find('[data-test="ask-user-answer-detail"]').exists()).toBe(true);
  });

  it('自定义回答：带「自定义」标签，字母为选项数后的下一个字母', async () => {
    const wrapper = mountRow(makeRecord({
      selectedIndex: -1,
      selected: '修改 ImomAgent 的代码吗，管理员应该可以查询所有的表才对吧',
      letter: 'D',
      custom: true,
    }));

    const value = wrapper.get('[data-test="ask-user-answer-value"]');
    expect(value.text()).toContain('D');
    expect(value.text()).toContain('自定义');
    expect(value.text()).toContain('修改 ImomAgent 的代码吗');

    await wrapper.get('[data-test="ask-user-answer-line"]').trigger('click');
    const options = wrapper.findAll('[data-test^="ask-user-answer-option-"]');
    expect(options.every((el) => !el.classes().includes('is-picked'))).toBe(true);
  });

  it('缺少选项参数的自定义回答不渲染字母徽标', () => {
    const wrapper = mountRow(makeRecord({
      options: [],
      selectedIndex: -1,
      selected: '先保留现状',
      letter: '',
      custom: true,
    }));

    expect(wrapper.find('.aua-letter').exists()).toBe(false);
    expect(wrapper.get('[data-test="ask-user-answer-value"]').text()).toContain('先保留现状');
  });

  it('自动决策：带「自动决策」标签', () => {
    const wrapper = mountRow(makeRecord({ decidedBy: 'jev' }));

    expect(wrapper.get('[data-test="ask-user-answer-value"]').text()).toContain('自动决策');
  });

  it('取消/超时：显示未作答与未回答状态，展开为说明文案', async () => {
    const wrapper = mountRow(makeRecord({
      selectedIndex: -1,
      selected: '',
      letter: '',
      cancelled: true,
    }));

    expect(wrapper.get('[data-test="ask-user-answer-status"]').text()).toContain('未回答');
    expect(wrapper.get('.aua-answer.is-cancelled').text()).toBe('未作答');

    await wrapper.get('[data-test="ask-user-answer-line"]').trigger('click');
    expect(wrapper.get('[data-test="ask-user-answer-detail"]').text()).toContain('已取消或超时，未作答');
  });
});
