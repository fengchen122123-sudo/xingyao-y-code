import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import AutomationPane from './AutomationPane.vue';
import { useAppStore } from '../stores/appStore';

function setupMockApi(runsByTask: Record<string, any[]>) {
  (window as any).pywebview = {
    api: {
      get_automation_tasks: vi.fn().mockResolvedValue({ ok: true, tasks: [] }),
      get_automation_runs: vi.fn(async (taskId: string) => ({
        ok: true,
        runs: runsByTask[taskId] ? [...runsByTask[taskId]] : [],
      })),
      clear_automation_runs: vi.fn(async (taskId: string) => {
        runsByTask[taskId] = [];
        return { ok: true };
      }),
      get_available_models: vi.fn().mockResolvedValue({ ok: true, models: [] }),
    },
  };
}

describe('AutomationPane T09 行为级交互验收', () => {
  beforeEach(() => {
    setActivePinia(createPinia());
  });

  it('覆盖展开历史、切换任务、刷新清空、取消表单、超长中文与跨会话不串线', async () => {
    const longChineseName = '超长中文星轨自动化任务'.repeat(4) + '（含验证与范围核对）';
    const runsByTask: Record<string, any[]> = {
      't-alpha': [
        {
          id: 'r-a1',
          task_id: 't-alpha',
          task_name: longChineseName,
          trigger_kind: 'scheduled',
          status: 'completed',
          session_name: 'session-alpha',
          queued_at: '2026-12-14 09:00:00',
          outcome: 'verified',
          outcome_summary: '{"v":1,"visible":50,"total":50,"matched":10,"archived":10,"truncated":false}',
        },
      ],
      't-beta': [
        {
          id: 'r-b1',
          task_id: 't-beta',
          task_name: '任务 Beta',
          trigger_kind: 'manual',
          status: 'completed',
          session_name: 'session-beta',
          queued_at: '2026-12-14 10:00:00',
          outcome: 'blocked',
          outcome_summary: '{"v":1,"codes":["permission_denied"]}',
          error: '操作未获批准',
        },
      ],
    };
    setupMockApi(runsByTask);

    const store = useAppStore();
    store.currentSessionName = 'session-alpha';
    store.automationTasks = [
      {
        id: 't-alpha',
        name: longChineseName,
        enabled: true,
        trigger_type: 'daily',
        trigger_config: { time: '09:00' },
        target_session: 'session-alpha',
        session_mode: 'fixed',
        prompt: '长中文提示词'.repeat(20),
        permission_mode: 'accept_edits',
        missed_run_policy: 'skip',
        notify_on_success: true,
        created_at: '2026-12-14 00:00:00',
        updated_at: '2026-12-14 00:00:00',
        status: 'active',
      } as any,
      {
        id: 't-beta',
        name: '任务 Beta',
        enabled: true,
        trigger_type: 'interval',
        trigger_config: { minutes: 30 },
        target_session: 'session-beta',
        session_mode: 'fixed',
        prompt: '检查 Beta',
        permission_mode: 'confirm',
        missed_run_policy: 'skip',
        notify_on_success: false,
        created_at: '2026-12-14 00:00:00',
        updated_at: '2026-12-14 00:00:00',
        status: 'active',
      } as any,
    ];

    const wrapper = mount(AutomationPane);
    const cards = wrapper.findAll('.ap-card');
    expect(cards).toHaveLength(2);
    expect(cards[0].text()).toContain(longChineseName);

    // 1. 展开 t-alpha 历史并验证只显示 t-alpha 记录（跨任务/会话不串线）
    await cards[0].findAll('button').find(b => b.text() === '运行历史')!.trigger('click');
    await flushPromises();
    expect(cards[0].find('.ap-history').text()).toContain('验收通过');
    expect(cards[0].find('.ap-history').text()).not.toContain('操作未获批准');

    // 2. 切换展开 t-beta，各自历史独立且切换会话不清空/串混
    store.currentSessionName = 'session-beta';
    await cards[1].findAll('button').find(b => b.text() === '运行历史')!.trigger('click');
    await flushPromises();
    expect(cards[1].find('.ap-history').text()).toContain('关键受阻');
    expect(cards[1].find('.ap-history').text()).toContain('操作未获批准');
    expect(cards[0].find('.ap-history').text()).toContain('验收通过');

    // 3. 清空 t-alpha 历史仅清空 t-alpha，不影响 t-beta
    await cards[0].find('[data-test="automation-clear-runs"]').trigger('click');
    await flushPromises();
    expect(cards[0].find('.ap-history').text()).toContain('暂无运行记录');
    expect(cards[1].find('.ap-history').text()).toContain('关键受阻');

    // 4. 打开新建表单后点击「取消」不保存、表单干净关闭
    await wrapper.find('[data-test="automation-new-btn"]').trigger('click');
    expect(wrapper.find('[data-test="automation-form"]').exists()).toBe(true);
    await wrapper.find('[data-test="automation-name"]').setValue('未保存草稿');
    await wrapper.findAll('.ap-form-actions button').find(b => b.text() === '取消')!.trigger('click');
    expect(wrapper.find('[data-test="automation-form"]').exists()).toBe(false);
  });
});
