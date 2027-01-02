import { mount, flushPromises } from '@vue/test-utils';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import GrowthSettings from './GrowthSettings.vue';

function mockApi(overrides: Record<string, any> = {}) {
  let settings = {
    enabled: true,
    learning_enabled: true,
    rules_enabled: true,
    user_key: 'fch',
  };
  let rules = [
    {
      id: 'rule01abcdef',
      kind: 'prompt',
      scope: 'global',
      must: '改代码前先跑单测',
      why: '避免回归',
      state: 'shadow',
      evidence_count: 2,
      distinct_sessions: 2,
      hit_count: 0,
      fp_count: 0,
      recommended: true,
    },
  ];
  let drafts = [
    {
      slug: 'sqlite-wal-lock',
      name: 'learned-sqlite-wal-lock',
      description: '启用 WAL 解决写锁冲突',
      hits: 3,
    },
  ];
  const api = {
    get_growth_settings: vi.fn(async () => ({
      ok: true,
      settings: { ...settings },
      snapshot: {
        user_key: settings.user_key || 'fch',
        title: '冯晨昊',
        stage: 'awakening',
        lessons_count: 97,
        last_learning_at: '2026-11-22T20:43:13',
        changelog: [
          '2026-11-22 15:00 [self] 旧记录',
          '2026-11-22 20:43 [self] 新记录',
        ],
      },
    })),
    set_growth_settings: vi.fn(
      async (
        enabled: boolean | null,
        learning: boolean | null,
        userKey: string | null,
        rulesEnabled?: boolean | null,
      ): Promise<{ ok: boolean; settings?: typeof settings; msg?: string }> => {
        if (enabled !== null) settings.enabled = enabled;
        if (learning !== null) settings.learning_enabled = learning;
        if (userKey !== null) settings.user_key = userKey;
        if (rulesEnabled !== undefined && rulesEnabled !== null) settings.rules_enabled = rulesEnabled;
        return { ok: true, settings: { ...settings } };
      },
    ),
    get_harness_rules: vi.fn(async () => ({
      ok: true,
      rules: rules.map((r) => ({ ...r })),
      counts: {
        all: rules.length,
        shadow: rules.filter((r) => r.state === 'shadow').length,
        active: rules.filter((r) => r.state === 'active').length,
        retired: rules.filter((r) => r.state === 'retired').length,
      },
    })),
    set_harness_rule_state: vi.fn(async (ruleId: string, state: string) => {
      rules = rules.map((r) => (r.id === ruleId ? { ...r, state } : r));
      return { ok: true, rule_id: ruleId, state, note: '已更新规则状态' };
    }),
    delete_harness_rule: vi.fn(async (ruleId: string) => {
      rules = rules.filter((r) => r.id !== ruleId);
      return { ok: true, rule_id: ruleId };
    }),
    get_lesson_skill_drafts: vi.fn(async () => ({
      ok: true,
      drafts: drafts.map((d) => ({ ...d })),
    })),
    promote_lesson_to_skill: vi.fn(async (slug: string, action: string) => {
      drafts = drafts.filter((d) => d.slug !== slug);
      return { ok: true, slug, action };
    }),
    trigger_self_evolution: vi.fn(async () => ({ ok: true, summary: 'done' })),
    reset_growth: vi.fn(async () => ({ ok: true })),
    export_growth_snapshot: vi.fn(async () => ({ ok: true, snapshot: { hello: 'world' } })),
    ...overrides,
  };
  (window as any).pywebview = { api };
  return api;
}

beforeEach(() => {
  vi.restoreAllMocks();
});

describe('GrowthSettings', () => {
  it('使用开关按钮渲染自我演化与经验学习开关，且无原生 checkbox/radio', async () => {
    mockApi();
    const wrapper = mount(GrowthSettings);
    await flushPromises();

    expect(wrapper.findAll('input[type="checkbox"]')).toHaveLength(0);
    expect(wrapper.findAll('input[type="radio"]')).toHaveLength(0);

    const enabledSw = wrapper.get('[data-test="growth-enabled-toggle"]');
    const learningSw = wrapper.get('[data-test="growth-learning-toggle"]');
    expect(enabledSw.attributes('role')).toBe('switch');
    expect(enabledSw.attributes('aria-checked')).toBe('true');
    expect(learningSw.attributes('role')).toBe('switch');
    expect(learningSw.attributes('aria-checked')).toBe('true');

    expect(wrapper.get('[data-test="growth-current-user"]').text()).toBe('fch');
    expect(wrapper.get('[data-test="growth-current-title"]').text()).toBe('冯晨昊');
    expect(wrapper.get('[data-test="growth-current-stage"]').text()).toBe('觉醒');
    expect(wrapper.get('[data-test="growth-lessons-count"]').text()).toBe('97');
    expect(wrapper.get('[data-test="growth-last-learning"]').text()).toBe('2026-11-22 20:43:13');
    const logRows = wrapper.findAll('.growth-changelog-row');
    expect(logRows).toHaveLength(2);
    expect(logRows[0].text()).toContain('新记录');
  });

  it('点击开关按钮立即保存并支持失败回滚', async () => {
    const api = mockApi();
    const wrapper = mount(GrowthSettings);
    await flushPromises();

    const enabledSw = wrapper.get('[data-test="growth-enabled-toggle"]');
    await enabledSw.trigger('click');
    await flushPromises();

    expect(api.set_growth_settings).toHaveBeenCalledWith(false, null, null);
    expect(enabledSw.attributes('aria-checked')).toBe('false');
    expect(wrapper.get('[data-test="growth-tip"]').text()).toContain('已保存');

    // 失败时回滚开关状态
    api.set_growth_settings.mockResolvedValueOnce({ ok: false, msg: '写盘被拒' });
    const learningSw = wrapper.get('[data-test="growth-learning-toggle"]');
    await learningSw.trigger('click');
    await flushPromises();
    expect(learningSw.attributes('aria-checked')).toBe('true');
    expect(wrapper.get('[data-test="growth-error"]').text()).toContain('写盘被拒');
  });

  it('支持保存用户标识与二次确认重置操作', async () => {
    const api = mockApi();
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const wrapper = mount(GrowthSettings);
    await flushPromises();

    await wrapper.get('[data-test="growth-user-key"]').setValue('work_user');
    await wrapper.get('[data-test="growth-save-user-key"]').trigger('click');
    await flushPromises();
    expect(api.set_growth_settings).toHaveBeenCalledWith(null, null, 'work_user');

    await wrapper.get('[data-test="growth-reset-self"]').trigger('click');
    await flushPromises();
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(api.reset_growth).toHaveBeenCalledWith('self');
  });

  it('支持规则开关、规则启用退役删除、技能草案操作与手动演化', async () => {
    const api = mockApi();
    const wrapper = mount(GrowthSettings);
    await flushPromises();

    expect(wrapper.findAll('input[type="checkbox"]')).toHaveLength(0);
    expect(wrapper.findAll('input[type="radio"]')).toHaveLength(0);

    const rulesSw = wrapper.get('[data-test="growth-rules-toggle"]');
    expect(rulesSw.attributes('role')).toBe('switch');
    await rulesSw.trigger('click');
    await flushPromises();
    expect(api.set_growth_settings).toHaveBeenCalledWith(null, null, null, false);

    expect(wrapper.get('[data-test="growth-rule-recommended"]').text()).toBe('推荐');
    await wrapper.get('[data-test="growth-rule-enable-rule01abcdef"]').trigger('click');
    await flushPromises();
    expect(api.set_harness_rule_state).toHaveBeenCalledWith('rule01abcdef', 'active');

    await wrapper.get('[data-test="growth-rule-retire-rule01abcdef"]').trigger('click');
    await flushPromises();
    expect(api.set_harness_rule_state).toHaveBeenCalledWith('rule01abcdef', 'retired');

    await wrapper.get('[data-test="growth-rule-delete-rule01abcdef"]').trigger('click');
    await flushPromises();
    expect(api.delete_harness_rule).toHaveBeenCalledWith('rule01abcdef');

    await wrapper.get('[data-test="growth-draft-enable-sqlite-wal-lock"]').trigger('click');
    await flushPromises();
    expect(api.promote_lesson_to_skill).toHaveBeenCalledWith('sqlite-wal-lock', 'enable');

    await wrapper.get('[data-test="growth-trigger-evolution"]').trigger('click');
    await flushPromises();
    expect(api.trigger_self_evolution).toHaveBeenCalledTimes(1);
  });

  it('渲染她的小日子卡片：默认关闭、开启后可添加与完成小目标', async () => {
    let companion: any = {
      ok: true,
      enabled: false,
      snapshot: { days_known: 1, streak: 1, turns_seen: 0, gap_bucket: 'none' },
      goals: { active: [], archive: [] },
    };
    const api: any = mockApi({
      companion_status: vi.fn(async () => companion),
      companion_set_enabled: vi.fn(async (enabled: boolean) => {
        companion = { ...companion, enabled };
        return companion;
      }),
      companion_add_goal: vi.fn(async (title: string) => {
        companion = {
          ...companion,
          goals: {
            ...companion.goals,
            active: [{ id: 'g1', title, why: '', next_step: '', progress: [] }],
          },
        };
        return companion;
      }),
      companion_goal_action: vi.fn(async () => {
        companion = { ...companion, goals: { ...companion.goals, active: [] } };
        return companion;
      }),
      companion_clear: vi.fn(async () => companion),
    });
    const wrapper = mount(GrowthSettings);
    await flushPromises();

    expect(wrapper.get('[data-test="companion-state-pill"]').text()).toBe('已关闭');
    expect(wrapper.get('[data-test="companion-off-hint"]').text()).toContain('未启用');
    expect(wrapper.find('[data-test="companion-goals-list"]').exists()).toBe(false);

    await wrapper.get('[data-test="companion-enabled-toggle"]').trigger('click');
    await flushPromises();
    expect(api.companion_set_enabled).toHaveBeenCalledWith(true);
    expect(wrapper.get('[data-test="companion-state-pill"]').text()).toBe('已启用');
    expect(wrapper.get('[data-test="companion-goals-empty"]').text()).toContain('还没有自己的小目标');

    await wrapper.get('[data-test="companion-goal-input"]').setValue('整理常用调试命令速查');
    await wrapper.get('[data-test="companion-goal-add"]').trigger('click');
    await flushPromises();
    expect(api.companion_add_goal).toHaveBeenCalledWith('整理常用调试命令速查');
    expect(wrapper.get('[data-test="companion-goal-row-g1"]').text()).toContain('整理常用调试命令速查');

    await wrapper.get('[data-test="companion-goal-done-g1"]').trigger('click');
    await flushPromises();
    expect(api.companion_goal_action).toHaveBeenCalledWith('g1', 'complete');
    expect(wrapper.find('[data-test="companion-goals-empty"]').exists()).toBe(true);
  });
});
