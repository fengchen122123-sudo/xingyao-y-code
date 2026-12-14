import { mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AutomationPane from './AutomationPane.vue';
import { useAppStore } from '../stores/appStore';

function mockApi() {
  (window as any).pywebview = {
    api: {
      get_automation_tasks: vi.fn().mockResolvedValue({ ok: true, tasks: [] }),
      get_automation_runs: vi.fn().mockResolvedValue({ ok: true, runs: [] }),
      get_available_models: vi.fn().mockResolvedValue({ ok: true, models: [] }),
    },
  };
}

describe('AutomationPane 运行历史与业务验收分开显示', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
    mockApi();
  });

  it('区分 verified / partial / blocked / unverified / 历史缺字段 / 非法 JSON / 取消优先', async () => {
    const store = useAppStore();
    const task = {
      id: 't-1',
      name: '归档测试',
      enabled: true,
      trigger_type: 'daily',
      trigger_config: { time: '09:00' },
      target_session: '会话',
      session_mode: 'per_run',
      prompt: '归档',
      permission_mode: 'accept_edits',
      missed_run_policy: 'skip',
      notify_on_success: true,
      created_at: '2026-12-14 00:00:00',
      updated_at: '2026-12-14 00:00:00',
      status: 'active',
    } as any;

    const runs = [
      {
        id: 'r-verified',
        task_id: 't-1',
        task_name: '归档测试',
        trigger_kind: 'manual',
        status: 'completed',
        session_name: 's',
        queued_at: '2026-12-14 09:00:00',
        outcome: 'verified',
        outcome_summary: '{"v":1,"visible":159,"total":819,"matched":27,"archived":27,"truncated":true}',
      },
      {
        id: 'r-blocked',
        task_id: 't-1',
        task_name: '归档测试',
        trigger_kind: 'scheduled',
        status: 'completed',
        session_name: 's',
        queued_at: '2026-12-14 08:00:00',
        outcome: 'blocked',
        outcome_summary: '{"v":1,"codes":["automation_requires_confirmation"]}',
      },
      {
        id: 'r-unverified',
        task_id: 't-1',
        task_name: '归档测试',
        trigger_kind: 'scheduled',
        status: 'completed',
        session_name: 's',
        queued_at: '2026-12-14 07:00:00',
        outcome: 'unverified',
        outcome_summary: '{bad-json',
      },
      {
        id: 'r-legacy',
        task_id: 't-1',
        task_name: '归档测试',
        trigger_kind: 'scheduled',
        status: 'completed',
        session_name: 's',
        queued_at: '2026-12-14 06:00:00',
      },
      {
        id: 'r-cancelled',
        task_id: 't-1',
        task_name: '归档测试',
        trigger_kind: 'scheduled',
        status: 'cancelled',
        session_name: 's',
        queued_at: '2026-12-14 05:00:00',
        outcome: 'verified',
      },
    ];
    (window as any).pywebview.api.get_automation_runs.mockResolvedValue({ ok: true, runs });
    store.automationTasks = [task];
    store.automationRuns['t-1'] = runs as any;

    const wrapper = mount(AutomationPane);
    const historyBtn = wrapper.findAll('button').find(b => b.text() === '运行历史');
    expect(historyBtn).toBeTruthy();
    await historyBtn!.trigger('click');
    await Promise.resolve();
    await Promise.resolve();

    const outcomes = wrapper.findAll('[data-test="automation-run-outcome"]').map(e => e.text());
    expect(outcomes).toEqual([
      '验收通过',
      '关键受阻',
      '已结束，未设置自动验收',
      '历史记录（未核验）',
    ]);

    const scopes = wrapper.findAll('[data-test="automation-run-scope"]').map(e => e.text());
    expect(scopes[0]).toContain('范围 159/819（部分）');
    expect(scopes[0]).toContain('归档 27');
    expect(scopes[1]).toContain('无人值守需确认');
  });

  it('内置归档配置入口默认关闭，勾选后透传 archive_policy', async () => {
    const saveSpy = vi.fn().mockResolvedValue({ ok: true, id: 't-new' });
    (window as any).pywebview.api.save_automation_task = saveSpy;
    const wrapper = mount(AutomationPane);
    const newBtn = wrapper.findAll('button').find(b => b.text().includes('新建'));
    expect(newBtn).toBeTruthy();
    await newBtn!.trigger('click');

    expect(wrapper.find('[data-test="automation-archive-options"]').exists()).toBe(false);
    await wrapper.find('[data-test="automation-name"]').setValue('清理过期会话');
    await wrapper.find('[data-test="automation-prompt"]').setValue('内置归档');
    await wrapper.find('[data-test="automation-archive-enabled"]').setValue(true);
    expect(wrapper.find('[data-test="automation-archive-options"]').exists()).toBe(true);
    await wrapper.find('[data-test="automation-archive-days"]').setValue(7);
    await wrapper.find('[data-test="automation-archive-scope"]').setValue('all');
    await wrapper.find('[data-test="automation-archive-confirmed"]').setValue(true);
    await wrapper.find('[data-test="automation-save"]').trigger('click');
    await Promise.resolve();

    expect(saveSpy).toHaveBeenCalledTimes(1);
    const saved = saveSpy.mock.calls[0][0];
    expect(saved.archive_policy).toEqual({
      kind: 'archive_expired_sessions',
      days: 7,
      scope: 'all',
      confirmed: true,
    });
  });
});
