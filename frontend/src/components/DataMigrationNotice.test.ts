import { afterEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount } from '@vue/test-utils';
import { createPinia, setActivePinia } from 'pinia';

import DataMigrationNotice from './DataMigrationNotice.vue';
import DataMigrationModal from './DataMigrationModal.vue';
import { useAppStore } from '../stores/appStore';

describe('DataMigrationNotice and DataMigrationModal', () => {
  afterEach(() => {
    delete (window as any).pywebview;
    delete (window as any).__ycRemoteBridge;
    delete (window as any).__ycMobileShimLoaded;
  });

  it('renders non-blocking reminder with exact wording and supports dismiss and preflight open', async () => {
    setActivePinia(createPinia());
    const store = useAppStore();

    const dismissMock = vi.fn().mockResolvedValue({ ok: true });
    const preflightMock = vi.fn().mockResolvedValue({ ok: true, preflight_id: 'pf-1', status: 'checking' });
    (window as any).pywebview = {
      api: {
        dismiss_migration_reminder: dismissMock,
        start_migration_preflight: preflightMock,
      },
    };

    store.migrationReminder = {
      visible: true,
      claimId: 'claim-1',
      version: '1.4.10',
      currentDir: 'C:\\Users\\demo\\.ycode',
      targetDir: 'C:\\Users\\demo\\.xingyaocode',
    };

    const notice = mount(DataMigrationNotice);
    expect(notice.text()).toContain('可以迁移星瑶数据了');
    expect(notice.text()).toContain('立即迁移');
    expect(notice.text()).toContain('本版本不再提醒');

    await notice.get('[data-test="migration-notice-dismiss"]').trigger('click');
    await flushPromises();
    expect(dismissMock).toHaveBeenCalledWith('dismiss_version', 'claim-1');
    expect(store.migrationReminder.visible).toBe(false);

    // Re-open reminder and click 立即迁移
    store.migrationReminder.visible = true;
    store.migrationReminder.claimId = 'claim-2';
    await flushPromises();
    await notice.get('[data-test="migration-notice-start"]').trigger('click');
    await flushPromises();
    expect(preflightMock).toHaveBeenCalledTimes(1);
    expect(store.migrationModal.open).toBe(true);
    expect(store.migrationModal.mode).toBe('preflight');
  });

  it('shows checking spinner without fake percentage, then ready details and safe cancel', async () => {
    setActivePinia(createPinia());
    const store = useAppStore();
    const cancelPreflight = vi.fn().mockResolvedValue({ ok: true });
    (window as any).pywebview = {
      api: {
        cancel_migration_preflight: cancelPreflight,
      },
    };

    store.migrationModal.open = true;
    store.migrationModal.mode = 'preflight';
    store.migrationModal.preflight = { preflight_id: 'pf-1', status: 'checking', message: '正在检查数据…' };

    const modal = mount(DataMigrationModal);
    expect(modal.get('[data-test="migration-preflight-checking"]').text()).toContain('正在检查数据');
    expect(modal.text()).not.toMatch(/\d+%/);
    expect((modal.get('[data-test="migration-preflight-confirm"]').element as HTMLButtonElement).disabled).toBe(true);

    // Transition to ready via bridge event
    store.handleBridgeEvent({
      type: 'data_migration_updated',
      data: {
        preflight: {
          preflight_id: 'pf-1',
          status: 'ready',
          can_start: true,
          blocking_reasons: [],
          current_dir: 'C:\\Users\\demo\\.ycode',
          target_dir: 'C:\\Users\\demo\\.xingyaocode',
          db_count: 2,
          file_count: 15,
          total_bytes: 2048,
          required_bytes: 16777216,
          free_bytes: 1073741824,
          paused_features: ['新对话与后台任务发送'],
          cleanup_scope: '切换验证成功后立即清理已核验的旧文件。',
        },
      },
    });
    await flushPromises();
    expect(modal.text()).toContain('迁移期间会暂停新任务。完成后星瑶会重启，验证成功才会清理已迁移的旧文件。');
    expect((modal.get('[data-test="migration-preflight-confirm"]').element as HTMLButtonElement).disabled).toBe(false);

    await modal.get('[data-test="migration-preflight-cancel"]').trigger('click');
    await flushPromises();
    expect(cancelPreflight).toHaveBeenCalledWith('pf-1');
    expect(store.migrationModal.open).toBe(false);
  });

  it('renders remnant inspector summary and applies safe remnant plan', async () => {
    setActivePinia(createPinia());
    const store = useAppStore();
    const applyPlan = vi.fn().mockResolvedValue({
      ok: true,
      copied_count: 1,
      cleaned_count: 2,
      preserved_count: 0,
      still_in_use_count: 0,
    });
    const inspectRemnants = vi.fn().mockResolvedValue({
      ok: true,
      plan_id: 'plan-2',
      legacy_exists: false,
      summary: {
        missing_count: 0,
        identical_count: 0,
        conflict_count: 0,
        legacy_db_count: 0,
        cache_group_count: 0,
        unknown_top_count: 0,
        unknown_file_count: 0,
        unsafe_count: 0,
        in_use_count: 0,
        total_bytes: 0,
      },
      items: {},
    });
    (window as any).pywebview = {
      api: {
        apply_legacy_remnants_plan: applyPlan,
        inspect_legacy_remnants: inspectRemnants,
        get_data_migration_status: vi.fn().mockResolvedValue({ state: 'already_new', active_dir: 'C:\\Users\\demo\\.xingyaocode', legacy_dir: 'C:\\Users\\demo\\.ycode', target_dir: 'C:\\Users\\demo\\.xingyaocode', is_custom: false, has_legacy_remnants: false, can_migrate: false, can_check_remnants: true, can_retry_cleanup: false, in_progress: false }),
      },
    };

    store.migrationModal.open = true;
    store.migrationModal.mode = 'remnants';
    store.migrationModal.remnants = {
      ok: true,
      plan_id: 'plan-1',
      legacy_exists: true,
      summary: {
        missing_count: 1,
        identical_count: 2,
        conflict_count: 1,
        legacy_db_count: 1,
        cache_group_count: 1,
        unknown_top_count: 1,
        unknown_file_count: 3,
        unsafe_count: 0,
        in_use_count: 0,
        total_bytes: 4096,
      },
      items: {
        missing: ['persona.json'],
        conflicts: [{ rel: 'config.json', reason: '同名内容不同' }],
        unknown: [{ rel: 'custom_notes', is_dir: true, file_count: 3, size: 100 }],
      },
    };

    const modal = mount(DataMigrationModal);
    expect(modal.get('[data-test="remnants-summary"]').text()).toContain('缺失可补齐');
    expect(modal.text()).toContain('新目录已有正式数据库，不会用旧数据库覆盖或自动合并');

    await modal.get('[data-test="remnants-apply"]').trigger('click');
    await flushPromises();
    expect(applyPlan).toHaveBeenCalledWith('plan-1', expect.objectContaining({ copy_missing: true, clean_identical: true }));
    expect(inspectRemnants).toHaveBeenCalledTimes(1);
    expect(modal.get('[data-test="remnants-empty"]').text()).toContain('旧目录已清理完成');
  });
});
